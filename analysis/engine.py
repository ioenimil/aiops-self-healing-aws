"""Analysis orchestration (contracts/analysis-flow.md flow steps 1–7).

Runs as a parallel EventBridge consumer of the same alarm rule as the
remediation Lambda — fail-open is structural, and this engine additionally
guarantees it never re-raises: every path collapses to an outcome of
succeeded | failed | skipped, with a best-effort Slack note and audit write.
All effects arrive through the injected Deps so every branch is testable
with plain mocks (same pattern as remediation/decision.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from analysis import bedrock, context_gather, slack
from analysis.context_gather import AnalysisContext

logger = logging.getLogger(__name__)

OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_FAILED = "failed"
OUTCOME_SKIPPED = "skipped"

INCIDENT_WINDOW_MINUTES = 30
INCIDENT_RETRY_DELAY_SECONDS = 30
NO_EVIDENCE_NOTICE = "No application log evidence was found for this window."


@dataclass(frozen=True)
class Config:
    kill_switch_param: str
    analysis_switch_param: str
    log_group_name: str
    asg_name: str
    incidents_table: str
    slack_webhook_url: str
    bedrock_model_id: str
    # Needed to reconstruct the remediation pk (alarm_name#<tg arn suffix>)
    # for incident-item correlation (research.md R7).
    target_group_arn: str
    settle_seconds: int = 75
    insights_poll_seconds: int = 30


@dataclass
class Deps:
    """Injected effects — bound to aws.py/slack.py in handler, mocks in tests."""

    get_parameter: Callable[[str], str]
    start_insights_query: Callable[[str, int, int, str], str]
    get_insights_results: Callable[[str], dict[str, Any]]
    describe_scaling_activities: Callable[[str], list[dict[str, Any]]]
    converse: Callable[[str, str, str], dict[str, Any]]
    query_incident_window: Callable[[str, str, str], dict[str, Any] | None]
    update_incident_analysis: Callable[[str, str, dict[str, Any]], None]
    put_item: Callable[[dict[str, Any]], None]
    post_slack: Callable[[dict[str, Any]], bool]
    sleep: Callable[[float], None]
    now: Callable[[], datetime]


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _switch_value(deps: Deps, param: str) -> str:
    """Unreadable switch reads as disabled — analysis is optional, so any
    doubt means skip (never a crash, never a retry storm)."""
    try:
        return deps.get_parameter(param)
    except Exception:  # noqa: BLE001
        logger.exception("switch %s unreadable — treating as disabled", param)
        return "unreadable"


def _find_incident(
    alarm_name: str, state_changed_at: str, cfg: Config, deps: Deps
) -> dict[str, Any] | None:
    """Latest incident item for this alarm within ±30 min of the state
    change; retry once after 30 s (remediation may still be writing it)."""
    tg_suffix = cfg.target_group_arn.split(":")[-1]
    pk = f"{alarm_name}#{tg_suffix}"
    try:
        anchor = _parse_iso(state_changed_at)
    except (ValueError, AttributeError, TypeError):
        anchor = deps.now()
    window = timedelta(minutes=INCIDENT_WINDOW_MINUTES)
    start_sk = _iso(anchor - window)
    end_sk = _iso(anchor + window)

    for attempt in range(2):
        item = deps.query_incident_window(pk, start_sk, end_sk)
        if item:
            return item
        if attempt == 0:
            deps.sleep(INCIDENT_RETRY_DELAY_SECONDS)
    return None


def _write_audit(
    alarm_name: str,
    state_changed_at: str,
    ai_analysis: dict[str, Any],
    cfg: Config,
    deps: Deps,
) -> str | None:
    """UpdateItem the incident's ai_analysis map, else write the orphan item
    (data-model.md fallback). Returns the incident_id when resolved."""
    incident = _find_incident(alarm_name, state_changed_at, cfg, deps)
    if incident:
        deps.update_incident_analysis(
            incident["alarm_target"], incident["detected_at"], ai_analysis
        )
        return incident.get("incident_id")

    deps.put_item(
        {
            "alarm_target": f"alarm#{alarm_name}",
            "detected_at": f"analysis#{ai_analysis['analyzed_at']}",
            "record_type": "analysis_orphan",
            "alarm_name": alarm_name,
            **ai_analysis,
        }
    )
    return None


def _elapsed_ms(started: datetime, deps: Deps) -> int:
    return int((deps.now() - started).total_seconds() * 1000)


def run(event: dict[str, Any], cfg: Config, deps: Deps) -> dict[str, Any]:
    detail = event.get("detail") or {}
    alarm_name = detail.get("alarmName") or "unknown"
    state_changed_at = (detail.get("state") or {}).get("timestamp") or ""
    started = deps.now()

    try:
        return _run(event, alarm_name, state_changed_at, started, cfg, deps)
    except Exception:  # noqa: BLE001 — the handler must never re-raise (step 7)
        logger.exception("unexpected analysis error — recording failed outcome")
        incident_id = None
        try:
            deps.post_slack(
                slack.build_payload(
                    "ai_unavailable",
                    {"alarm_name": alarm_name, "reason": "unexpected_error"},
                )
            )
        except Exception:  # noqa: BLE001 — best-effort only
            logger.exception("best-effort Slack note failed")
        try:
            incident_id = _write_audit(
                alarm_name,
                state_changed_at,
                {
                    "status": OUTCOME_FAILED,
                    "reason": "unexpected_error",
                    "latency_ms": _elapsed_ms(started, deps),
                    "posted_to_slack": False,
                    "analyzed_at": _iso(deps.now()),
                },
                cfg,
                deps,
            )
        except Exception:  # noqa: BLE001 — best-effort only
            logger.exception("best-effort audit write failed")
        return {
            "outcome": OUTCOME_FAILED,
            "alarm_name": alarm_name,
            "incident_id": incident_id,
        }


def _run(
    event: dict[str, Any],
    alarm_name: str,
    state_changed_at: str,
    started: datetime,
    cfg: Config,
    deps: Deps,
) -> dict[str, Any]:
    # ── Step 1: switches. Either ≠ "true" ⇒ skipped, audit only, NO Slack
    # (intentional disablement is not a failure — research.md R8).
    if _switch_value(deps, cfg.kill_switch_param) != "true":
        return _finish_skipped(
            alarm_name, state_changed_at, "kill_switch_disabled", started, cfg, deps
        )
    if _switch_value(deps, cfg.analysis_switch_param) != "true":
        return _finish_skipped(
            alarm_name, state_changed_at, "analysis_disabled", started, cfg, deps
        )

    # ── Step 2: settle so app logs reach CloudWatch and remediation has
    # started writing the incident item.
    deps.sleep(cfg.settle_seconds)

    # ── Step 3: gather (best-effort; an empty bundle still proceeds, FR-007).
    context = context_gather.gather(event, cfg, deps)

    # ── Step 4: Bedrock — one attempt, parsed per contract.
    result = bedrock.summarize(context, cfg.bedrock_model_id, deps.converse)
    analyzed_at = _iso(deps.now())

    if not result["ok"]:
        payload = slack.build_payload(
            "ai_unavailable", {"alarm_name": alarm_name, "reason": result["reason"]}
        )
        posted = deps.post_slack(payload)
        ai_analysis = {
            "status": OUTCOME_FAILED,
            "reason": result["reason"],
            "latency_ms": _elapsed_ms(started, deps),
            "posted_to_slack": posted,
            "analyzed_at": analyzed_at,
        }
        incident_id = _write_audit(
            alarm_name, state_changed_at, ai_analysis, cfg, deps
        )
        return {
            "outcome": OUTCOME_FAILED,
            "alarm_name": alarm_name,
            "incident_id": incident_id,
        }

    summary = result["summary"]
    # Grounding guard (research.md R5): belt-and-braces on top of the prompt.
    if context.is_empty():
        summary["root_cause"] = f"{NO_EVIDENCE_NOTICE} {summary['root_cause']}".strip()
        summary["confidence"] = "low"

    # ── Step 6 first half: resolve the incident id so the Slack message can
    # carry it (audit UpdateItem happens right after the post).
    incident = _find_incident(alarm_name, state_changed_at, cfg, deps)
    incident_id = incident.get("incident_id") if incident else None

    # ── Step 5: Slack summary (post() never raises).
    payload = slack.build_payload(
        "ai_summary",
        {
            "alarm_name": alarm_name,
            "incident_id": incident_id,
            "confidence": summary["confidence"],
            "model_id": cfg.bedrock_model_id,
            "analyzed_at": analyzed_at,
            "root_cause": summary["root_cause"],
            "evidence": summary["evidence"][:5],
            "recommended_action": summary["recommended_action"],
        },
    )
    posted = deps.post_slack(payload)

    # ── Step 6: audit enrichment.
    ai_analysis = {
        "status": OUTCOME_SUCCEEDED,
        "model_id": cfg.bedrock_model_id,
        "input_tokens": result["usage"]["input_tokens"],
        "output_tokens": result["usage"]["output_tokens"],
        "latency_ms": _elapsed_ms(started, deps),
        "root_cause": summary["root_cause"],
        "confidence": summary["confidence"],
        "recommended_action": summary["recommended_action"],
        "evidence": summary["evidence"][:5],
        "posted_to_slack": posted,
        "analyzed_at": analyzed_at,
    }
    if incident:
        deps.update_incident_analysis(
            incident["alarm_target"], incident["detected_at"], ai_analysis
        )
    else:
        incident_id = _write_audit(
            alarm_name, state_changed_at, ai_analysis, cfg, deps
        )

    logger.info(
        "analysis complete",
        extra={"incident_id": incident_id, "outcome": OUTCOME_SUCCEEDED},
    )
    return {
        "outcome": OUTCOME_SUCCEEDED,
        "alarm_name": alarm_name,
        "incident_id": incident_id,
    }


def _finish_skipped(
    alarm_name: str,
    state_changed_at: str,
    reason: str,
    started: datetime,
    cfg: Config,
    deps: Deps,
) -> dict[str, Any]:
    incident_id = None
    try:
        incident_id = _write_audit(
            alarm_name,
            state_changed_at,
            {
                "status": OUTCOME_SKIPPED,
                "reason": reason,
                "latency_ms": _elapsed_ms(started, deps),
                "posted_to_slack": False,
                "analyzed_at": _iso(deps.now()),
            },
            cfg,
            deps,
        )
    except Exception:  # noqa: BLE001 — a skip must never crash the Lambda
        logger.exception("audit write for skipped analysis failed")
    logger.info(
        "analysis skipped", extra={"incident_id": incident_id, "outcome": reason}
    )
    return {
        "outcome": OUTCOME_SKIPPED,
        "alarm_name": alarm_name,
        "incident_id": incident_id,
    }
