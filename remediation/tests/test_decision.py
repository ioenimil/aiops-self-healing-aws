"""Decision-branch unit tests with mocked AWS clients — the ladder engine
matrix from contracts/lambda-ladder-flow.md plus the 003 guard branches and
the audit-completeness guarantee. No real AWS calls anywhere."""

from __future__ import annotations

from unittest.mock import MagicMock

from botocore.exceptions import ClientError

from remediation import decision
from remediation.tests.conftest import (
    ALARM_NAME,
    CPU_ALARM_NAME,
    DETECTED_AT,
    appended_attempts,
    audit_writes,
)


# ── Foundational: alarm → class routing ──────────────────────────────────────


def test_unknown_alarm_is_ignored(alarm_event, cfg, deps):
    alarm_event["detail"]["alarmName"] = "some-unrelated-alarm"
    result = decision.run(alarm_event, cfg, deps)
    assert result["outcome"] == "ignored"
    deps.put_incident.assert_not_called()
    deps.post_slack.assert_not_called()


def test_5xx_alarm_routes_to_error_rate_ladder(alarm_event, cfg, deps):
    decision.run(alarm_event, cfg, deps)
    final = audit_writes(deps)
    assert final["failure_class"] == "error_rate"
    # error_rate rung 0 is the restart runbook
    deps.start_automation.assert_called_once_with(["i-0abc"])
    deps.start_capacity_runbook.assert_not_called()


def test_cpu_alarm_routes_to_saturation_ladder(cpu_alarm_event, cfg, deps):
    decision.run(cpu_alarm_event, cfg, deps)
    final = audit_writes(deps)
    assert final["failure_class"] == "saturation"
    # saturation rung 0 is scale-out — never a restart
    deps.start_automation.assert_not_called()
    deps.start_capacity_runbook.assert_called_once_with(2)


def test_non_alarm_event_is_ignored(cfg, deps):
    result = decision.run(
        {"detail": {"alarmName": "x", "state": {"value": "OK"}}}, cfg, deps
    )
    assert result["outcome"] == "ignored"
    deps.put_incident.assert_not_called()
    deps.post_slack.assert_not_called()


# ── Foundational: incident record shape ──────────────────────────────────────


def test_happy_path_auto_resolved(alarm_event, cfg, deps):
    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    final = audit_writes(deps)
    assert final["action"] == "restart_runbook"
    assert final["detected_at"] == DETECTED_AT
    assert final["instance_ids"] == ["i-0abc"]
    assert final["status"] == "resolved"
    assert final["ladder_position"] == 0
    assert final["runbook_execution_id"] == "exec-123"
    assert final["remediated_at"] and final["verified_at"]
    assert final["verified"] is True
    assert final["outcome"] == "auto_resolved"
    assert final["notified"] is True
    attempts = appended_attempts(deps)
    assert len(attempts) == 1
    assert attempts[0]["action"] == "restart_runbook"
    assert attempts[0]["outcome"] == "recovered"
    assert attempts[0]["verified"] is True
    deps.post_slack.assert_called_once()
    deps.invoke_self_async.assert_not_called()


def test_slack_failure_never_breaks_audit(alarm_event, cfg, deps):
    deps.post_slack = MagicMock(return_value=False)

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    final = audit_writes(deps)
    assert final["outcome"] == "auto_resolved"
    assert final["notified"] is False


def test_zero_instances_escalates_without_runbook(alarm_event, cfg, deps):
    deps.get_instance_ids = MagicMock(return_value=[])

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "escalated_no_instances"
    final = audit_writes(deps)
    assert final["action"] == "none_no_instances"
    deps.start_automation.assert_not_called()
    deps.post_slack.assert_called_once()


# ── Kill switch (fail-safe, re-checked every rung) ───────────────────────────


def _assert_disabled(result, deps):
    assert result["outcome"] == "disabled"
    final = audit_writes(deps)
    assert final["action"] == "none_disabled"
    deps.start_automation.assert_not_called()
    deps.get_instance_ids.assert_not_called()
    deps.post_slack.assert_called_once()


def test_kill_switch_false_disables(alarm_event, cfg, deps):
    deps.get_kill_switch = MagicMock(return_value="false")
    _assert_disabled(decision.run(alarm_event, cfg, deps), deps)


def test_kill_switch_missing_parameter_fails_safe(alarm_event, cfg, deps):
    deps.get_kill_switch = MagicMock(
        side_effect=ClientError(
            {"Error": {"Code": "ParameterNotFound", "Message": "missing"}},
            "GetParameter",
        )
    )
    _assert_disabled(decision.run(alarm_event, cfg, deps), deps)


def test_kill_switch_read_error_fails_safe(alarm_event, cfg, deps):
    deps.get_kill_switch = MagicMock(side_effect=RuntimeError("ssm down"))
    _assert_disabled(decision.run(alarm_event, cfg, deps), deps)


def test_kill_switch_flipped_mid_ladder_blocks_and_closes(
    continuation_event, open_incident, cfg, deps
):
    deps.get_incident = MagicMock(return_value=open_incident)
    deps.get_kill_switch = MagicMock(return_value="false")

    result = decision.run(continuation_event, cfg, deps)

    assert result["outcome"] == "disabled"
    attempts = appended_attempts(deps)
    assert attempts and attempts[-1]["outcome"] == "blocked"
    final = audit_writes(deps)
    assert final["status"] == "escalated"
    assert final["outcome"] == "disabled"
    # A disabled system never acts — no runbook, no page mention.
    deps.start_capacity_runbook.assert_not_called()
    deps.post_slack.assert_called_once()


# ── Cooldown / loop prevention ───────────────────────────────────────────────


def _recent_incident(action: str, detected_at: str = "2026-07-07T11:55:00Z"):
    return {"action": action, "detected_at": detected_at, "outcome": "auto_resolved"}


def test_recent_remediation_triggers_loop_escalation(alarm_event, cfg, deps):
    deps.query_latest_incident = MagicMock(
        return_value=_recent_incident("restart_runbook")
    )

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "loop_escalated"
    final = audit_writes(deps)
    assert final["action"] == "none_loop_suspected"
    deps.start_automation.assert_not_called()
    deps.post_slack.assert_called_once()


def test_remediation_older_than_window_proceeds(alarm_event, cfg, deps):
    deps.query_latest_incident = MagicMock(
        return_value=_recent_incident("restart_runbook", "2026-07-07T11:40:00Z")
    )

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    deps.start_automation.assert_called_once()


def test_alarm_during_open_incident_loop_escalates(alarm_event, cfg, deps):
    deps.query_latest_incident = MagicMock(
        return_value=dict(
            _recent_incident("restart_runbook", "2026-07-07T11:40:00Z"),
            status="open",
        )
    )

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "loop_escalated"
    deps.start_automation.assert_not_called()


def test_escalated_incident_rearms_after_cooldown_expiry(alarm_event, cfg, deps):
    # Terminal escalated incident older than the cooldown ⇒ a fresh alarm
    # opens a brand-new incident (re-arm is cooldown expiry only).
    deps.query_latest_incident = MagicMock(
        return_value=dict(
            _recent_incident("page_human", "2026-07-07T11:40:00Z"),
            status="escalated",
            outcome="escalated_paged",
        )
    )

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    deps.put_incident.assert_called_once()


def test_escalated_incident_within_cooldown_suppresses(alarm_event, cfg, deps):
    deps.query_latest_incident = MagicMock(
        return_value=dict(
            _recent_incident("page_human"),
            status="escalated",
            outcome="escalated_paged",
        )
    )

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "loop_escalated"
    deps.start_automation.assert_not_called()


def test_recent_disabled_record_does_not_block(alarm_event, cfg, deps):
    deps.query_latest_incident = MagicMock(
        return_value=_recent_incident("none_disabled")
    )

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    deps.start_automation.assert_called_once()


def test_conditional_put_collision_escalates(alarm_event, cfg, deps):
    deps.put_incident = MagicMock(return_value=False)

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "loop_escalated"
    deps.start_automation.assert_not_called()
    deps.post_slack.assert_called_once()
    # The concurrent owner holds the audit item — no update from this side.
    deps.update_incident.assert_not_called()


# ── US2: ladder advancement & continuation ───────────────────────────────────


def test_restart_failure_advances_via_continuation(alarm_event, cfg, deps):
    deps.get_automation_status = MagicMock(return_value="Failed")

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "escalating"
    attempts = appended_attempts(deps)
    assert attempts[0]["action"] == "restart_runbook"
    assert attempts[0]["outcome"] == "not_recovered"
    assert attempts[0]["verified"] is False
    final = audit_writes(deps)
    assert final["ladder_position"] == 1
    deps.invoke_self_async.assert_called_once()
    continuation = deps.invoke_self_async.call_args.args[0]
    assert continuation["source"] == "selfheal.continuation"
    assert continuation["ladder_position"] == 1
    assert continuation["alarm_target"] == f"{ALARM_NAME}#targetgroup/app/abc123"
    assert continuation["detected_at"] == DETECTED_AT
    deps.post_slack.assert_called_once()  # rung_failed message


def test_restart_verification_timeout_advances(alarm_event, cfg, deps):
    deps.get_target_states = MagicMock(return_value=["unhealthy"])

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "escalating"
    assert deps.get_target_states.call_count > 1
    deps.invoke_self_async.assert_called_once()


def test_scale_out_failure_pages_inline(continuation_event, open_incident, cfg, deps):
    # Rung 1 (scale-out) of the error-rate ladder fails ⇒ next rung is the
    # page, executed inline in the same invocation.
    deps.get_incident = MagicMock(return_value=open_incident)
    deps.get_automation_status = MagicMock(return_value="Failed")
    deps.get_target_states = MagicMock(return_value=["unhealthy"])

    result = decision.run(continuation_event, cfg, deps)

    assert result["outcome"] == "escalated_paged"
    attempts = appended_attempts(deps)
    assert [a["action"] for a in attempts] == ["scale_out_runbook", "page_human"]
    final = audit_writes(deps)
    assert final["status"] == "escalated"
    assert final["outcome"] == "escalated_paged"
    deps.invoke_self_async.assert_not_called()
    deps.post_slack.assert_called_once()  # the page itself


def test_self_invoke_failure_falls_back_to_inline_page(alarm_event, cfg, deps):
    deps.get_automation_status = MagicMock(return_value="Failed")
    deps.invoke_self_async = MagicMock(side_effect=RuntimeError("throttled"))

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "escalated_paged"
    final = audit_writes(deps)
    assert final["status"] == "escalated"
    assert final["outcome"] == "escalated_paged"
    attempts = appended_attempts(deps)
    assert attempts[-1]["action"] == "page_human"


def test_duplicate_continuation_is_noop(continuation_event, open_incident, cfg, deps):
    deps.get_incident = MagicMock(return_value=open_incident)
    deps.claim_continuation = MagicMock(return_value=False)

    result = decision.run(continuation_event, cfg, deps)

    assert result["outcome"] == "duplicate_ignored"
    deps.start_capacity_runbook.assert_not_called()
    deps.append_attempt.assert_not_called()
    deps.post_slack.assert_not_called()


def test_escalated_incident_never_continued(continuation_event, open_incident, cfg, deps):
    deps.get_incident = MagicMock(
        return_value=dict(open_incident, status="escalated")
    )

    result = decision.run(continuation_event, cfg, deps)

    assert result["outcome"] == "ignored"
    deps.start_capacity_runbook.assert_not_called()
    deps.append_attempt.assert_not_called()


def test_continuation_for_missing_incident_ignored(continuation_event, cfg, deps):
    deps.get_incident = MagicMock(return_value=None)
    result = decision.run(continuation_event, cfg, deps)
    assert result["outcome"] == "ignored"
    deps.append_attempt.assert_not_called()


def test_page_post_failure_still_records_escalated(
    continuation_event, open_incident, cfg, deps
):
    deps.get_incident = MagicMock(return_value=open_incident)
    deps.get_automation_status = MagicMock(return_value="Failed")
    deps.get_target_states = MagicMock(return_value=["unhealthy"])
    deps.post_slack = MagicMock(return_value=False)

    result = decision.run(continuation_event, cfg, deps)

    assert result["outcome"] == "escalated_paged"
    final = audit_writes(deps)
    assert final["status"] == "escalated"
    assert final["outcome"] == "escalated_paged"
    assert final["notified"] is False


def test_scale_out_success_resolves_on_continuation(
    continuation_event, open_incident, cfg, deps
):
    deps.get_incident = MagicMock(return_value=open_incident)
    deps.get_capacity = MagicMock(return_value=(1, 2))  # desired 1 → runbook → 2 in service

    # get_capacity is consulted twice: pre-check (must be < 2 to act) then
    # verification (in-service must equal 2). Model that with side effects.
    deps.get_capacity = MagicMock(side_effect=[(1, 1), (2, 2), (2, 2)])

    result = decision.run(continuation_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    final = audit_writes(deps)
    assert final["status"] == "resolved"
    attempts = appended_attempts(deps)
    assert attempts[0]["action"] == "scale_out_runbook"
    assert attempts[0]["outcome"] == "recovered"
    deps.start_capacity_runbook.assert_called_once_with(2)


# ── US1: saturation scale-out rung ───────────────────────────────────────────


def test_saturation_scale_out_resolves(cpu_alarm_event, cfg, deps):
    deps.get_capacity = MagicMock(side_effect=[(1, 1), (2, 2), (2, 2)])

    result = decision.run(cpu_alarm_event, cfg, deps)

    assert result["outcome"] == "auto_resolved"
    final = audit_writes(deps)
    assert final["failure_class"] == "saturation"
    assert final["status"] == "resolved"
    assert final["verified"] is True
    deps.start_capacity_runbook.assert_called_once_with(2)
    deps.start_automation.assert_not_called()


def test_scale_out_verify_requires_in_service_two(cpu_alarm_event, cfg, deps):
    # Targets healthy but only one instance ever in service ⇒ not verified.
    deps.get_capacity = MagicMock(return_value=(1, 1))
    deps.get_target_states = MagicMock(return_value=["healthy"])

    result = decision.run(cpu_alarm_event, cfg, deps)

    assert result["outcome"] == "escalated_paged"  # saturation next rung is page
    attempts = appended_attempts(deps)
    assert attempts[0]["verified"] is False


def test_scale_out_at_max_capacity_is_blocked_and_advances(cpu_alarm_event, cfg, deps):
    deps.get_capacity = MagicMock(return_value=(2, 2))

    result = decision.run(cpu_alarm_event, cfg, deps)

    # blocked rung ⇒ ladder advances; saturation next rung is the page
    assert result["outcome"] == "escalated_paged"
    attempts = appended_attempts(deps)
    assert attempts[0]["action"] == "scale_out_runbook"
    assert attempts[0]["outcome"] == "blocked"
    deps.start_capacity_runbook.assert_not_called()


def test_saturation_ladder_has_no_restart_rung():
    assert "restart_runbook" not in decision.LADDERS["saturation"]
    assert decision.LADDERS["saturation"] == ("scale_out_runbook", "page_human")


# ── US3: scale-in check ──────────────────────────────────────────────────────


def _quiet_history(deps):
    """No incident touched recently for any monitored PK."""
    deps.query_latest_incident = MagicMock(return_value=None)


def _scaled_out(deps):
    deps.get_capacity = MagicMock(return_value=(2, 2))


def test_scale_in_noop_when_desired_not_two(scale_in_event, cfg, deps):
    _quiet_history(deps)
    deps.get_capacity = MagicMock(return_value=(1, 1))

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"
    deps.put_incident.assert_not_called()
    deps.post_slack.assert_not_called()


def test_scale_in_noop_when_alarm_not_ok(scale_in_event, cfg, deps):
    _quiet_history(deps)
    _scaled_out(deps)
    deps.describe_alarm_states = MagicMock(
        return_value={ALARM_NAME: "OK", CPU_ALARM_NAME: "ALARM"}
    )

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"
    deps.start_capacity_runbook.assert_not_called()
    deps.post_slack.assert_not_called()


def test_scale_in_noop_when_targets_unhealthy(scale_in_event, cfg, deps):
    _quiet_history(deps)
    _scaled_out(deps)
    deps.get_target_states = MagicMock(return_value=["healthy", "unhealthy"])

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"
    deps.post_slack.assert_not_called()


def test_scale_in_noop_when_recent_incident_resets_clock(scale_in_event, cfg, deps):
    _scaled_out(deps)
    # An incident touched 5 minutes ago (12:03 clock, verified 11:58).
    deps.query_latest_incident = MagicMock(
        return_value={
            "action": "scale_out_runbook",
            "detected_at": "2026-07-07T11:40:00Z",
            "verified_at": "2026-07-07T11:58:00Z",
            "status": "resolved",
        }
    )

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"
    deps.start_capacity_runbook.assert_not_called()


def test_scale_in_noop_when_incident_open(scale_in_event, cfg, deps):
    _scaled_out(deps)
    deps.query_latest_incident = MagicMock(
        return_value={
            "action": "restart_runbook",
            "detected_at": "2026-07-07T11:00:00Z",
            "status": "open",
        }
    )

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"


def test_scale_in_happy_path(scale_in_event, cfg, deps):
    _quiet_history(deps)
    deps.get_capacity = MagicMock(side_effect=[(2, 2), (1, 1), (1, 1)])

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "scaled_in"
    deps.start_capacity_runbook.assert_called_once_with(1)
    final = audit_writes(deps)
    assert final["failure_class"] == "scale_in"
    assert final["alarm_target"] == "scale-in#app-asg"
    assert final["status"] == "resolved"
    assert final["outcome"] == "scaled_in"
    deps.post_slack.assert_called_once()


def test_scale_in_respects_kill_switch_silently(scale_in_event, cfg, deps):
    _quiet_history(deps)
    _scaled_out(deps)
    deps.get_kill_switch = MagicMock(return_value="false")

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"
    deps.start_capacity_runbook.assert_not_called()
    # No audit spam every 5 minutes while disabled.
    deps.put_incident.assert_not_called()
    deps.post_slack.assert_not_called()


def test_scale_in_own_cooldown(scale_in_event, cfg, deps):
    _scaled_out(deps)

    def latest(pk):
        if pk.startswith("scale-in#"):
            return {
                "action": "scale_in_runbook",
                "detected_at": "2026-07-07T11:55:00Z",
                "status": "resolved",
            }
        return None

    deps.query_latest_incident = MagicMock(side_effect=latest)

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "noop"
    deps.start_capacity_runbook.assert_not_called()


def test_scale_in_failure_notifies_but_never_pages(scale_in_event, cfg, deps):
    _quiet_history(deps)
    _scaled_out(deps)
    deps.get_automation_status = MagicMock(return_value="Failed")

    result = decision.run(scale_in_event, cfg, deps)

    assert result["outcome"] == "failed"
    final = audit_writes(deps)
    assert final["outcome"] == "failed"
    deps.post_slack.assert_called_once()
    payload = deps.post_slack.call_args.args[0]
    assert "<!channel>" not in str(payload)
    deps.invoke_self_async.assert_not_called()


# ── Audit completeness ───────────────────────────────────────────────────────


def test_unexpected_exception_still_records_terminal_outcome(alarm_event, cfg, deps):
    deps.get_automation_status = MagicMock(side_effect=RuntimeError("api exploded"))

    result = decision.run(alarm_event, cfg, deps)

    assert result["outcome"] == "failed"
    final = audit_writes(deps)
    assert final["outcome"] == "failed"
    deps.post_slack.assert_called_once()
