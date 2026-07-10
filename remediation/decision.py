"""Remediation decision brain: the five constitutional guards, in order,
executed one escalation-ladder rung per invocation.

kill switch → cooldown/idempotency → runbook execution (delegated to SSM
Automation — this code never restarts or resizes anything itself) → recovery
verification → audit record + Slack notification on every outcome.

The order is constitutional (Principle II) and MUST NOT be changed
(contracts/lambda-ladder-flow.md). Three event shapes are accepted: a
CloudWatch alarm state change (starts a ladder at rung 0), a
`selfheal.continuation` async self-invocation (runs the next rung of an open
incident), and a `selfheal.scale-in-check` schedule tick. All AWS/Slack/time
effects arrive via the injected Deps so every branch is unit-testable with
plain mocks.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from remediation import slack

logger = logging.getLogger(__name__)

RUNBOOK_POLL_SECONDS = 10
VERIFY_POLL_SECONDS = 15
TTL_DAYS = 90

CONTINUATION_SOURCE = "selfheal.continuation"
SCALE_IN_SOURCE = "selfheal.scale-in-check"

# Per-class escalation ladders (data-model.md). The saturation ladder has no
# restart rung — restarting a CPU-saturated service on the same instance does
# not address saturation (research R4).
LADDERS: dict[str, tuple[str, ...]] = {
    "error_rate": ("restart_runbook", "scale_out_runbook", "page_human"),
    "saturation": ("scale_out_runbook", "page_human"),
    "scale_in": ("scale_in_runbook",),
}

# Actions that mean "automation acted (or paged)" — a fresh alarm within the
# cooldown window of one of these escalates instead of acting again (R8).
_COOLDOWN_ACTIONS = {
    "restart_runbook",
    "scale_out_runbook",
    "scale_in_runbook",
    "page_human",
}


@dataclass(frozen=True)
class Config:
    kill_switch_param: str
    incidents_table: str
    runbook_name: str
    automation_role_arn: str
    asg_name: str
    target_group_arn: str
    slack_webhook_url: str
    cooldown_seconds: int = 900
    verify_timeout_seconds: int = 300
    runbook_timeout_seconds: int = 480
    # 004 additions: alarm→failure-class routing, capacity runbook, ladder
    # continuation self-invoke target, and the sustained-recovery window that
    # gates automated scale-in.
    alarm_class_map: dict[str, str] = field(default_factory=dict)
    capacity_runbook_name: str = ""
    lambda_arn: str = ""
    scale_in_recovery_seconds: int = 900


@dataclass
class Deps:
    """Injected effects — bound to aws.py/slack.py in handler, mocks in tests."""

    get_kill_switch: Callable[[], str]
    query_latest_incident: Callable[[str], dict[str, Any] | None]
    put_incident: Callable[[dict[str, Any]], bool]
    update_incident: Callable[[str, str, dict[str, Any]], None]
    get_instance_ids: Callable[[], list[str]]
    start_automation: Callable[[list[str]], str]
    get_automation_status: Callable[[str], str]
    get_target_states: Callable[[], list[str]]
    post_slack: Callable[[dict[str, Any]], bool]
    sleep: Callable[[float], None]
    now: Callable[[], datetime]
    # 004 additions
    get_incident: Callable[[str, str], dict[str, Any] | None]
    get_capacity: Callable[[], tuple[int, int]]  # (desired, in_service)
    describe_alarm_states: Callable[[list[str]], dict[str, str]]
    invoke_self_async: Callable[[dict[str, Any]], None]
    append_attempt: Callable[[str, str, list[dict[str, Any]], dict[str, Any]], None]
    claim_continuation: Callable[[str, str, int], bool]
    start_capacity_runbook: Callable[[int], str]


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strip(incident: dict[str, Any]) -> dict[str, Any]:
    """Persistable view: drop the in-memory-only keys ("_"-prefixed)."""
    return {key: value for key, value in incident.items() if not key.startswith("_")}


def _finish(
    deps: Deps,
    incident: dict[str, Any],
    item_exists: bool,
    payload_type: str | None = None,
) -> dict[str, Any]:
    """Guard 5: persist the audit record, then notify Slack (audit first —
    a Slack failure only flips notified, never the outcome)."""
    if item_exists:
        deps.update_incident(
            incident["alarm_target"],
            incident["detected_at"],
            {
                key: incident[key]
                for key in (
                    "action",
                    "outcome",
                    "status",
                    "verified",
                    "runbook_execution_id",
                    "instance_ids",
                    "remediated_at",
                    "verified_at",
                )
                if key in incident
            },
        )
    else:
        deps.put_incident(_strip(incident))

    payload = slack.build_payload(payload_type or incident["outcome"], incident)
    notified = deps.post_slack(payload)
    incident["notified"] = notified
    deps.update_incident(
        incident["alarm_target"], incident["detected_at"], {"notified": notified}
    )
    logger.info(
        "incident finished",
        extra={"incident_id": incident["incident_id"], "outcome": incident["outcome"]},
    )
    return {"incident_id": incident["incident_id"], "outcome": incident["outcome"]}


def run(event: dict[str, Any], cfg: Config, deps: Deps) -> dict[str, Any]:
    source = event.get("source")
    if source == CONTINUATION_SOURCE:
        return _run_continuation(event, cfg, deps)
    if source == SCALE_IN_SOURCE:
        return _run_scale_in_check(cfg, deps)
    return _run_alarm(event, cfg, deps)


def _run_alarm(event: dict[str, Any], cfg: Config, deps: Deps) -> dict[str, Any]:
    detail = event.get("detail") or {}
    alarm_name = detail.get("alarmName")
    state = (detail.get("state") or {}).get("value")
    if not alarm_name or state != "ALARM":
        # Defense in depth behind the EventBridge rule filter.
        logger.warning("ignoring event without alarmName/ALARM state")
        return {"incident_id": None, "outcome": "ignored"}

    failure_class = cfg.alarm_class_map.get(alarm_name)
    if failure_class not in LADDERS:
        logger.warning("ignoring alarm with no failure-class mapping: %s", alarm_name)
        return {"incident_id": None, "outcome": "ignored"}

    now = deps.now()
    raw_timestamp = (detail.get("state") or {}).get("timestamp")
    try:
        detected_at = _iso(_parse_iso(raw_timestamp))
    except (ValueError, AttributeError, TypeError):
        detected_at = _iso(now)

    tg_suffix = cfg.target_group_arn.split(":")[-1]
    incident: dict[str, Any] = {
        "alarm_target": f"{alarm_name}#{tg_suffix}",
        "detected_at": detected_at,
        "incident_id": str(uuid.uuid4()),
        "alarm_name": alarm_name,
        "failure_class": failure_class,
        "status": "open",
        "ladder_position": 0,
        "attempts": [],
        "verified": False,
        "notified": False,
        "ttl": int((now + timedelta(days=TTL_DAYS)).timestamp()),
    }

    try:
        return _decide_alarm(incident, cfg, deps)
    except Exception:  # noqa: BLE001 — every path must record a terminal outcome
        return _record_unexpected_failure(incident, deps)


def _record_unexpected_failure(incident: dict[str, Any], deps: Deps) -> dict[str, Any]:
    logger.exception("unexpected error — recording failed outcome")
    incident.setdefault("action", LADDERS[incident["failure_class"]][0])
    incident["outcome"] = "failed"
    incident["status"] = "escalated"
    incident["failed_stage"] = incident.get("failed_stage", "unexpected_error")
    try:
        return _finish(
            deps,
            incident,
            item_exists=incident.get("_item_created", False),
            payload_type="failed",
        )
    except Exception:  # noqa: BLE001
        logger.exception("audit write failed for incident %s", incident["incident_id"])
        return {"incident_id": incident["incident_id"], "outcome": "failed"}


def _decide_alarm(incident: dict[str, Any], cfg: Config, deps: Deps) -> dict[str, Any]:
    # ── Guard 1: kill switch. Any value ≠ "true", missing parameter, or read
    # error means disabled — fail safe, never fail open.
    if not _kill_switch_enabled(deps):
        incident["action"] = "none_disabled"
        incident["outcome"] = "disabled"
        incident["status"] = "escalated"
        return _finish(deps, incident, item_exists=False)

    # ── Guard 2: cooldown / idempotency. A fresh alarm during an open
    # incident, or within the cooldown of a remediated/escalated one,
    # escalates instead of acting again (R8). Continuations are exempt —
    # they are the same incident.
    latest = deps.query_latest_incident(incident["alarm_target"])
    if latest:
        in_cooldown = False
        if latest.get("status") == "open":
            in_cooldown = True
        elif latest.get("action") in _COOLDOWN_ACTIONS:
            age = deps.now() - _parse_iso(latest["detected_at"])
            in_cooldown = age.total_seconds() < cfg.cooldown_seconds
        if in_cooldown:
            incident["action"] = "none_loop_suspected"
            incident["outcome"] = "loop_escalated"
            incident["status"] = "escalated"
            incident["previous_detected_at"] = latest["detected_at"]
            return _finish(deps, incident, item_exists=False)

    # Claim the incident before acting. A conditional-put failure means a
    # concurrent invocation already owns this exact incident — escalate and
    # stop without acting twice (the owner writes the audit record).
    incident["action"] = LADDERS[incident["failure_class"]][0]
    incident["rung_claimed"] = True
    if not deps.put_incident(_strip(incident)):
        logger.warning("incident already claimed by a concurrent invocation")
        incident["outcome"] = "loop_escalated"
        deps.post_slack(slack.build_payload("loop_escalated", incident))
        return {"incident_id": incident["incident_id"], "outcome": "loop_escalated"}
    incident["_item_created"] = True

    return _execute_rung(incident, cfg, deps, position=0)


def _run_continuation(
    event: dict[str, Any], cfg: Config, deps: Deps
) -> dict[str, Any]:
    pk = event.get("alarm_target")
    sk = event.get("detected_at")
    position = int(event.get("ladder_position", -1))
    if not pk or not sk or position < 1:
        logger.warning("malformed continuation event — ignoring")
        return {"incident_id": None, "outcome": "ignored"}

    stored = deps.get_incident(pk, sk)
    if not stored:
        logger.warning("continuation for unknown incident %s/%s — ignoring", pk, sk)
        return {"incident_id": None, "outcome": "ignored"}
    incident = dict(stored)
    incident["_item_created"] = True

    ladder = LADDERS.get(incident.get("failure_class", ""), ())
    if incident.get("status") != "open" or position >= len(ladder):
        # Escalated/resolved incidents are never continued; re-arm is
        # cooldown expiry only (R8). Out-of-bounds positions are a loop guard.
        logger.warning("continuation for non-open incident — ignoring")
        return {"incident_id": incident.get("incident_id"), "outcome": "ignored"}

    # ── Guard 1 re-checked EVERY rung: a kill switch flipped mid-ladder
    # blocks the rung and closes the incident with a suppression notice —
    # a disabled system never acts, and never pages.
    if not _kill_switch_enabled(deps):
        moment = _iso(deps.now())
        attempt = {
            "action": ladder[position],
            "started_at": moment,
            "finished_at": moment,
            "verified": False,
            "outcome": "blocked",
        }
        incident["action"] = "none_disabled"
        incident["outcome"] = "disabled"
        incident["status"] = "escalated"
        deps.append_attempt(
            pk,
            sk,
            [attempt],
            {"action": "none_disabled", "outcome": "disabled", "status": "escalated"},
        )
        notified = deps.post_slack(slack.build_payload("disabled", incident))
        deps.update_incident(pk, sk, {"notified": notified})
        return {"incident_id": incident["incident_id"], "outcome": "disabled"}

    # ── Guard 2 (continuation form): a conditional claim on the exact rung —
    # a duplicated async delivery loses the claim and exits without acting.
    if not deps.claim_continuation(pk, sk, position):
        logger.info("duplicate continuation for %s/%s rung %s — no-op", pk, sk, position)
        return {"incident_id": incident.get("incident_id"), "outcome": "duplicate_ignored"}

    try:
        return _execute_rung(incident, cfg, deps, position=position)
    except Exception:  # noqa: BLE001 — every path must record a terminal outcome
        return _record_unexpected_failure(incident, deps)


def _execute_rung(
    incident: dict[str, Any], cfg: Config, deps: Deps, position: int
) -> dict[str, Any]:
    """Run exactly one rung: Guard 3 (delegated runbook) → Guard 4 (verify)
    → Guard 5 (audit then notify) → advance or terminate."""
    pk, sk = incident["alarm_target"], incident["detected_at"]
    ladder = LADDERS[incident["failure_class"]]
    action = ladder[position]
    incident["_rung_label"] = f"attempt {position + 1}/{len(ladder)}: {action}"
    attempt: dict[str, Any] = {"action": action, "started_at": _iso(deps.now())}
    blocked_reason: str | None = None
    verified = False

    if action == "restart_runbook":
        # ── Guard 3 precondition: resolve restart targets.
        instance_ids = deps.get_instance_ids()
        if not instance_ids:
            incident["action"] = "none_no_instances"
            incident["outcome"] = "escalated_no_instances"
            incident["status"] = "escalated"
            return _finish(deps, incident, item_exists=True)
        incident["instance_ids"] = instance_ids

        # ── Guard 3: delegated execution — SSM Automation is the hands.
        execution_id = deps.start_automation(instance_ids)
        verified = _run_and_verify(incident, attempt, execution_id, cfg, deps)

    elif action == "scale_out_runbook":
        desired, _in_service = deps.get_capacity()
        if desired >= 2:
            # Already at the ASG maximum — nothing to scale; the rung is
            # blocked by a guardrail and the ladder advances (spec edge case).
            blocked_reason = "already at maximum capacity (desired=2)"
        else:
            execution_id = deps.start_capacity_runbook(2)
            verified = _run_and_verify(
                incident, attempt, execution_id, cfg, deps, required_in_service=2
            )

    attempt["finished_at"] = _iso(deps.now())
    attempt["verified"] = verified
    attempt["outcome"] = (
        "recovered" if verified else ("blocked" if blocked_reason else "not_recovered")
    )
    incident["_blocked_reason"] = blocked_reason

    if verified:
        incident["verified"] = True
        incident["verified_at"] = attempt["finished_at"]
        incident["status"] = "resolved"
        incident["outcome"] = "auto_resolved"
        incident["action"] = action
        incident["attempts"] = list(incident.get("attempts", [])) + [attempt]
        deps.append_attempt(
            pk,
            sk,
            [attempt],
            {
                key: incident[key]
                for key in (
                    "action",
                    "outcome",
                    "status",
                    "verified",
                    "verified_at",
                    "remediated_at",
                    "runbook_execution_id",
                    "instance_ids",
                )
                if key in incident
            },
        )
        payload_type = "rung_blocked" if blocked_reason else "rung_resolved"
        notified = deps.post_slack(slack.build_payload(payload_type, incident))
        deps.update_incident(pk, sk, {"notified": notified})
        logger.info(
            "rung verified — incident resolved",
            extra={"incident_id": incident["incident_id"], "outcome": "auto_resolved"},
        )
        return {"incident_id": incident["incident_id"], "outcome": "auto_resolved"}

    # ── Advance: the rung did not restore service.
    next_position = position + 1
    next_action = ladder[next_position]
    incident["_next_action"] = next_action

    if next_action == "page_human":
        # The terminal rung is executed inline — a page needs no runbook.
        return _page(incident, [attempt], cfg, deps, next_position)

    # Hand the next rung to a fresh invocation (each rung must fit the Lambda
    # timeout on its own — research R3). Audit the failed rung first.
    incident["ladder_position"] = next_position
    incident["attempts"] = list(incident.get("attempts", [])) + [attempt]
    deps.append_attempt(
        pk,
        sk,
        [attempt],
        {
            "action": action,
            "ladder_position": next_position,
            "rung_claimed": False,
            **({"runbook_execution_id": incident["runbook_execution_id"]}
               if "runbook_execution_id" in incident else {}),
            **({"instance_ids": incident["instance_ids"]}
               if "instance_ids" in incident else {}),
        },
    )
    payload_type = "rung_blocked" if blocked_reason else "rung_failed"
    notified = deps.post_slack(slack.build_payload(payload_type, incident))
    deps.update_incident(pk, sk, {"notified": notified})

    try:
        deps.invoke_self_async(
            {
                "source": CONTINUATION_SOURCE,
                "alarm_target": pk,
                "detected_at": sk,
                "ladder_position": next_position,
            }
        )
    except Exception:  # noqa: BLE001 — a lost continuation must never end silently
        logger.exception("continuation self-invoke failed — paging inline instead")
        return _page(incident, [], cfg, deps, next_position + 1)

    logger.info(
        "rung failed — continuing ladder",
        extra={"incident_id": incident["incident_id"], "outcome": "escalating"},
    )
    return {"incident_id": incident["incident_id"], "outcome": "escalating"}


def _page(
    incident: dict[str, Any],
    prior_attempts: list[dict[str, Any]],
    cfg: Config,
    deps: Deps,
    page_position: int,
) -> dict[str, Any]:
    """Terminal rung: audit the escalation, then send the high-urgency page.
    A failed page POST still leaves status=escalated in the audit record."""
    pk, sk = incident["alarm_target"], incident["detected_at"]
    moment = _iso(deps.now())
    page_attempt = {
        "action": "page_human",
        "started_at": moment,
        "finished_at": moment,
        "verified": False,
        "outcome": "escalated",
    }
    incident["action"] = "page_human"
    incident["outcome"] = "escalated_paged"
    incident["status"] = "escalated"
    incident["ladder_position"] = page_position
    incident["attempts"] = list(incident.get("attempts", [])) + prior_attempts + [
        page_attempt
    ]

    # Best-effort live context for the page body — never block the page on it.
    try:
        desired, in_service = deps.get_capacity()
        incident["_capacity"] = f"desired {desired}, in service {in_service}"
    except Exception:  # noqa: BLE001
        incident["_capacity"] = "unknown"
    try:
        states = deps.get_target_states()
        incident["_target_health"] = ", ".join(states) if states else "no targets"
    except Exception:  # noqa: BLE001
        incident["_target_health"] = "unknown"
    incident["_cooldown_expires_epoch"] = int(
        (_parse_iso(sk) + timedelta(seconds=cfg.cooldown_seconds)).timestamp()
    )
    incident["_kill_switch_param"] = cfg.kill_switch_param

    # Guard 5: audit first — escalation state is never lost to a Slack outage.
    deps.append_attempt(
        pk,
        sk,
        prior_attempts + [page_attempt],
        {
            "action": "page_human",
            "outcome": "escalated_paged",
            "status": "escalated",
            "ladder_position": page_position,
        },
    )
    notified = deps.post_slack(slack.build_payload("paged", incident))
    deps.update_incident(pk, sk, {"notified": notified})
    logger.info(
        "ladder exhausted — human paged",
        extra={"incident_id": incident["incident_id"], "outcome": "escalated_paged"},
    )
    return {"incident_id": incident["incident_id"], "outcome": "escalated_paged"}


def _run_scale_in_check(cfg: Config, deps: Deps) -> dict[str, Any]:
    """Scheduled guarded scale-in (contracts/lambda-ladder-flow.md). Every
    precondition failure is a silent no-op — this fires every 5 minutes and
    must not spam the audit trail or Slack."""
    noop = {"incident_id": None, "outcome": "noop"}

    desired, _in_service = deps.get_capacity()
    if desired != 2:
        return noop

    alarm_names = list(cfg.alarm_class_map)
    states = deps.describe_alarm_states(alarm_names)
    if any(states.get(name) != "OK" for name in alarm_names):
        logger.info("scale-in check: an alarm is not OK — no-op")
        return noop

    targets = deps.get_target_states()
    if not targets or any(state != "healthy" for state in targets):
        logger.info("scale-in check: targets not all healthy — no-op")
        return noop

    # Sustained-recovery window: any incident open or touched within the
    # window resets the clock (FR-011).
    now = deps.now()
    tg_suffix = cfg.target_group_arn.split(":")[-1]
    for alarm_name in alarm_names:
        latest = deps.query_latest_incident(f"{alarm_name}#{tg_suffix}")
        if not latest:
            continue
        if latest.get("status") == "open":
            logger.info("scale-in check: incident still open — no-op")
            return noop
        touched = max(
            _parse_iso(latest[key])
            for key in ("detected_at", "remediated_at", "verified_at")
            if latest.get(key)
        )
        if (now - touched).total_seconds() < cfg.scale_in_recovery_seconds:
            logger.info("scale-in check: recovery window not yet met — no-op")
            return noop

    # ── Guard 1: kill switch. Silent no-op — notifying every 5 minutes while
    # disabled would be pure spam; the disabled state is already visible.
    if not _kill_switch_enabled(deps):
        logger.info("scale-in check: kill switch disabled — no-op")
        return noop

    # ── Guard 2: scale-in's own cooldown + claim on its own PK.
    pk = f"scale-in#{cfg.asg_name}"
    latest = deps.query_latest_incident(pk)
    if latest:
        recent = latest.get("status") == "open" or (
            latest.get("action") in _COOLDOWN_ACTIONS
            and (now - _parse_iso(latest["detected_at"])).total_seconds()
            < cfg.cooldown_seconds
        )
        if recent:
            logger.info("scale-in check: within scale-in cooldown — no-op")
            return noop

    incident: dict[str, Any] = {
        "alarm_target": pk,
        "detected_at": _iso(now),
        "incident_id": str(uuid.uuid4()),
        "alarm_name": "scheduled",
        "failure_class": "scale_in",
        "status": "open",
        "ladder_position": 0,
        "attempts": [],
        "action": "scale_in_runbook",
        "rung_claimed": True,
        "verified": False,
        "notified": False,
        "ttl": int((now + timedelta(days=TTL_DAYS)).timestamp()),
    }
    if not deps.put_incident(_strip(incident)):
        logger.info("scale-in check: concurrent claim lost — no-op")
        return noop
    incident["_item_created"] = True

    try:
        return _scale_in(incident, cfg, deps)
    except Exception:  # noqa: BLE001
        return _record_unexpected_failure(incident, deps)


def _scale_in(incident: dict[str, Any], cfg: Config, deps: Deps) -> dict[str, Any]:
    pk, sk = incident["alarm_target"], incident["detected_at"]
    attempt: dict[str, Any] = {
        "action": "scale_in_runbook",
        "started_at": _iso(deps.now()),
    }
    execution_id = deps.start_capacity_runbook(1)
    verified = _run_and_verify(
        incident, attempt, execution_id, cfg, deps, required_in_service=1
    )
    attempt["finished_at"] = _iso(deps.now())
    attempt["verified"] = verified
    attempt["outcome"] = "recovered" if verified else "not_recovered"

    incident["attempts"] = [attempt]
    incident["verified"] = verified
    incident["status"] = "resolved"
    incident["outcome"] = "scaled_in" if verified else "failed"
    if verified:
        incident["verified_at"] = attempt["finished_at"]
    deps.append_attempt(
        pk,
        sk,
        [attempt],
        {
            key: incident[key]
            for key in (
                "outcome",
                "status",
                "verified",
                "verified_at",
                "remediated_at",
                "runbook_execution_id",
            )
            if key in incident
        },
    )
    # Scale-in failure notifies but never pages (FR spec) — warning payload.
    payload_type = "scaled_in" if verified else "scale_in_failed"
    notified = deps.post_slack(slack.build_payload(payload_type, incident))
    deps.update_incident(pk, sk, {"notified": notified})
    return {"incident_id": incident["incident_id"], "outcome": incident["outcome"]}


def _run_and_verify(
    incident: dict[str, Any],
    attempt: dict[str, Any],
    execution_id: str,
    cfg: Config,
    deps: Deps,
    required_in_service: int | None = None,
) -> bool:
    """Poll the runbook to a terminal status, then Guard 4: verify recovery
    at the load balancer (plus in-service count for capacity changes).
    Missing or ambiguous data is never verified."""
    incident["runbook_execution_id"] = execution_id
    attempt["runbook_execution_id"] = execution_id
    status = _poll(
        lambda: deps.get_automation_status(execution_id),
        lambda value: value in ("Success", "Failed", "TimedOut", "Cancelled"),
        cfg.runbook_timeout_seconds,
        RUNBOOK_POLL_SECONDS,
        deps,
    )
    attempt["runbook_status"] = status or "polling timed out"
    if status != "Success":
        incident["failed_stage"] = f"runbook ({status or 'polling timed out'})"
        return False
    incident["remediated_at"] = _iso(deps.now())

    def _recovered(states: Any) -> bool:
        if not states or any(state != "healthy" for state in states):
            return False
        if required_in_service is not None:
            try:
                _desired, in_service = deps.get_capacity()
            except Exception:  # noqa: BLE001 — ambiguous data is never verified
                return False
            return in_service == required_in_service
        return True

    healthy = _poll(
        deps.get_target_states,
        _recovered,
        cfg.verify_timeout_seconds,
        VERIFY_POLL_SECONDS,
        deps,
        return_predicate=True,
    )
    if not healthy:
        incident["failed_stage"] = "verification timed out"
    return bool(healthy)


def _kill_switch_enabled(deps: Deps) -> bool:
    try:
        return deps.get_kill_switch() == "true"
    except Exception:  # noqa: BLE001
        logger.exception("kill switch unreadable — treating as disabled (fail-safe)")
        return False


def _poll(
    fetch: Callable[[], Any],
    done: Callable[[Any], bool],
    budget_seconds: int,
    interval_seconds: int,
    deps: Deps,
    return_predicate: bool = False,
) -> Any:
    """Poll fetch() until done() or the budget elapses (measured via deps.now
    so tests control time). Returns the last value, or done()'s truth when
    return_predicate is set."""
    deadline = deps.now() + timedelta(seconds=budget_seconds)
    value = fetch()
    while not done(value) and deps.now() < deadline:
        deps.sleep(interval_seconds)
        value = fetch()
    if return_predicate:
        return done(value)
    return value if done(value) else None
