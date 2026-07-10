"""engine.run() orchestration (T013) and fail-open behavior (T016)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from analysis import engine
from analysis.tests.conftest import ALARM_NAME, MODEL_ID, converse_response


def _analysis_written(deps: engine.Deps) -> dict:
    """The ai_analysis map from either the incident update or an orphan put."""
    if deps.update_incident_analysis.call_args_list:
        return deps.update_incident_analysis.call_args_list[-1].args[2]
    item = deps.put_item.call_args_list[-1].args[0]
    return item


def _slack_kinds(deps: engine.Deps) -> list[str]:
    kinds = []
    for call in deps.post_slack.call_args_list:
        text = json.dumps(call.args[0])
        if "AI analysis unavailable" in text:
            kinds.append("ai_unavailable")
        elif "AI analysis" in text:
            kinds.append("ai_summary")
    return kinds


# ── T013: happy path + audit + no-evidence guard + orphan fallback ──────────


def test_happy_path_succeeds_posts_slack_and_enriches_audit(alarm_event, cfg, deps):
    result = engine.run(alarm_event, cfg, deps)

    assert result["outcome"] == "succeeded"
    assert result["alarm_name"] == ALARM_NAME
    assert result["incident_id"] == "inc-1"
    assert _slack_kinds(deps) == ["ai_summary"]

    analysis = _analysis_written(deps)
    assert analysis["status"] == "succeeded"
    assert analysis["model_id"] == MODEL_ID
    assert analysis["input_tokens"] == 4000
    assert analysis["output_tokens"] == 200
    assert analysis["latency_ms"] > 0
    assert analysis["posted_to_slack"] is True
    assert analysis["confidence"] == "high"
    assert analysis["analyzed_at"]
    deps.put_item.assert_not_called()


def test_no_evidence_guard_prepends_notice_and_lowers_confidence(
    alarm_event, cfg, deps
):
    deps.get_insights_results = MagicMock(
        return_value={"status": "Complete", "results": []}
    )
    deps.describe_scaling_activities = MagicMock(return_value=[])

    engine.run(alarm_event, cfg, deps)

    analysis = _analysis_written(deps)
    assert analysis["root_cause"].startswith(
        "No application log evidence was found for this window."
    )
    assert analysis["confidence"] == "low"


def test_incident_retry_then_orphan_item_fallback(alarm_event, cfg, deps, clock):
    deps.query_incident_window = MagicMock(return_value=None)

    result = engine.run(alarm_event, cfg, deps)

    assert result["outcome"] == "succeeded"
    assert result["incident_id"] is None
    # two lookups per _find_incident call, 30 s apart
    assert deps.query_incident_window.call_count >= 2
    deps.update_incident_analysis.assert_not_called()
    orphan = deps.put_item.call_args.args[0]
    assert orphan["alarm_target"] == f"alarm#{ALARM_NAME}"
    assert orphan["detected_at"].startswith("analysis#")
    assert orphan["record_type"] == "analysis_orphan"
    assert orphan["status"] == "succeeded"


def test_settle_delay_applied_before_gather(alarm_event, cfg, deps, clock):
    start = clock.now()
    engine.run(alarm_event, cfg, deps)
    assert (clock.now() - start).total_seconds() >= cfg.settle_seconds


def test_slack_failure_flips_posted_flag_not_outcome(alarm_event, cfg, deps):
    deps.post_slack = MagicMock(return_value=False)
    result = engine.run(alarm_event, cfg, deps)
    assert result["outcome"] == "succeeded"
    assert _analysis_written(deps)["posted_to_slack"] is False


# ── T016: fail-open (US2) ────────────────────────────────────────────────────


def test_kill_switch_off_skips_without_slack(alarm_event, cfg, deps):
    deps.get_parameter = MagicMock(return_value="false")

    result = engine.run(alarm_event, cfg, deps)

    assert result["outcome"] == "skipped"
    deps.post_slack.assert_not_called()
    deps.converse.assert_not_called()
    analysis = _analysis_written(deps)
    assert analysis["status"] == "skipped"
    assert analysis["reason"] == "kill_switch_disabled"


def test_analysis_switch_off_skips_with_reason_analysis_disabled(
    alarm_event, cfg, deps
):
    def switches(name: str) -> str:
        return "false" if name == cfg.analysis_switch_param else "true"

    deps.get_parameter = MagicMock(side_effect=switches)

    result = engine.run(alarm_event, cfg, deps)

    assert result["outcome"] == "skipped"
    deps.post_slack.assert_not_called()
    assert _analysis_written(deps)["reason"] == "analysis_disabled"


def test_unreadable_switch_skips_never_raises(alarm_event, cfg, deps):
    deps.get_parameter = MagicMock(side_effect=RuntimeError("ssm down"))
    result = engine.run(alarm_event, cfg, deps)
    assert result["outcome"] == "skipped"
    deps.post_slack.assert_not_called()


def test_bedrock_exception_fails_with_unavailable_note_and_reason(
    alarm_event, cfg, deps
):
    deps.converse = MagicMock(side_effect=RuntimeError("Read timed out"))

    result = engine.run(alarm_event, cfg, deps)

    assert result["outcome"] == "failed"
    assert _slack_kinds(deps) == ["ai_unavailable"]
    analysis = _analysis_written(deps)
    assert analysis["status"] == "failed"
    assert analysis["reason"] == "bedrock_timeout"
    assert analysis["posted_to_slack"] is True


def test_empty_bedrock_response_fails_with_reason(alarm_event, cfg, deps):
    deps.converse = MagicMock(return_value=converse_response(text=""))
    result = engine.run(alarm_event, cfg, deps)
    assert result["outcome"] == "failed"
    assert _analysis_written(deps)["reason"] == "empty_response"


def test_gather_exceptions_still_proceed_to_bedrock(alarm_event, cfg, deps):
    deps.start_insights_query = MagicMock(side_effect=RuntimeError("denied"))
    deps.describe_scaling_activities = MagicMock(side_effect=RuntimeError("denied"))

    result = engine.run(alarm_event, cfg, deps)

    assert result["outcome"] == "succeeded"
    deps.converse.assert_called_once()
    user_message = deps.converse.call_args.args[2]
    assert "error-log query failed" in user_message
    assert "scaling-activity lookup failed" in user_message


def test_unexpected_exception_never_raises_and_records_failed(
    alarm_event, cfg, deps
):
    deps.query_incident_window = MagicMock(side_effect=RuntimeError("ddb down"))

    result = engine.run(alarm_event, cfg, deps)  # must not raise

    assert result["outcome"] == "failed"
    # best-effort unavailable note was attempted
    assert "ai_unavailable" in _slack_kinds(deps)


def test_audit_write_failure_in_skip_path_never_raises(alarm_event, cfg, deps):
    deps.get_parameter = MagicMock(return_value="false")
    deps.query_incident_window = MagicMock(side_effect=RuntimeError("ddb down"))
    result = engine.run(alarm_event, cfg, deps)
    assert result["outcome"] == "skipped"
