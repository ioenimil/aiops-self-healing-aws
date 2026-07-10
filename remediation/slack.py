"""Slack Block Kit payload builders + webhook sender for incident outcomes.

One message per incident outcome (contracts/slack-notifications.md). Every
payload carries the incident_id and alarm name for correlation with the
DynamoDB audit record. post() never raises: a Slack failure is reported as
False and recorded as notified=false — it must not fail the incident flow
(FR-011).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

_POST_TIMEOUT_SECONDS = 10


def _fields(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "type": "section",
        "fields": [
            {"type": "mrkdwn", "text": f"*{label}:* {value}"} for label, value in pairs
        ],
    }


def _payload(header: str, pairs: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "blocks": [
            {"type": "header", "text": {"type": "plain_text", "text": header}},
            _fields(pairs),
        ]
    }


def _duration(start_iso: str, end_iso: str) -> str:
    try:
        start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
        end = datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        total = int((end - start).total_seconds())
        return f"{total // 60}m {total % 60}s"
    except (ValueError, AttributeError, TypeError):
        return "unknown"


def build_auto_resolved(incident: dict[str, Any]) -> dict[str, Any]:
    mttr = _duration(incident.get("detected_at", ""), incident.get("remediated_at", ""))
    return _payload(
        f"✅ Incident auto-resolved: {incident.get('alarm_name', 'unknown alarm')}",
        [
            ("Detected", incident.get("detected_at", "unknown")),
            (
                "Action",
                "restart runbook on " + ", ".join(incident.get("instance_ids", [])),
            ),
            ("Remediated", incident.get("remediated_at", "unknown")),
            ("Verified healthy", incident.get("verified_at", "unknown")),
            ("MTTR", mttr),
            ("Incident", incident.get("incident_id", "unknown")),
        ],
    )


def build_failed(incident: dict[str, Any]) -> dict[str, Any]:
    return _payload(
        f"🚨 Remediation FAILED — human intervention required: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        [
            ("Detected", incident.get("detected_at", "unknown")),
            ("Runbook execution", incident.get("runbook_execution_id") or "not started"),
            ("Failed stage", incident.get("failed_stage", "unknown")),
            ("Remediated", incident.get("remediated_at") or "—"),
            ("Incident", incident.get("incident_id", "unknown")),
        ],
    )


def build_disabled(incident: dict[str, Any]) -> dict[str, Any]:
    return _payload(
        f"⏸️ Self-healing is disabled — alarm fired, NO action taken: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        [
            ("Detected", incident.get("detected_at", "unknown")),
            ("Kill switch", "/selfheal/enabled is not \"true\""),
            ("Action required", "human response — automation will not remediate"),
            ("Incident", incident.get("incident_id", "unknown")),
        ],
    )


def build_loop_escalated(incident: dict[str, Any]) -> dict[str, Any]:
    return _payload(
        f"🔁 Remediation loop suspected — escalating: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        [
            ("Detected", incident.get("detected_at", "unknown")),
            (
                "Previous remediation",
                incident.get("previous_detected_at", "within the cooldown window"),
            ),
            ("Action", "NO second restart performed — human investigation required"),
            ("Incident", incident.get("incident_id", "unknown")),
        ],
    )


def build_escalated_no_instances(incident: dict[str, Any]) -> dict[str, Any]:
    return _payload(
        f"🚨 Alarm fired but no in-service instances found — escalating: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        [
            ("Detected", incident.get("detected_at", "unknown")),
            ("Action", "no action taken — no restart targets resolvable from the ASG"),
            ("Incident", incident.get("incident_id", "unknown")),
        ],
    )


def _attachment(color: str, header: str, pairs: list[tuple[str, str]],
                text: str | None = None,
                extra_blocks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Colored-attachment payload (contracts/slack-notifications-v2.md).
    Mentions must live in the top-level text to trigger notification."""
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header}},
        _fields(pairs),
    ]
    if extra_blocks:
        blocks.extend(extra_blocks)
    payload: dict[str, Any] = {"attachments": [{"color": color, "blocks": blocks}]}
    if text:
        payload["text"] = text
    return payload


def _rung_pairs(incident: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        ("Failure class", incident.get("failure_class", "unknown")),
        ("Rung", incident.get("_rung_label", "unknown")),
        ("Detected", incident.get("detected_at", "unknown")),
        ("Incident", incident.get("incident_id", "unknown")),
    ]


def build_rung_resolved(incident: dict[str, Any]) -> dict[str, Any]:
    mttr = _duration(incident.get("detected_at", ""), incident.get("verified_at", ""))
    return _attachment(
        "good",
        f"✅ Recovered — {incident.get('_rung_label', 'rung')}: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        _rung_pairs(incident)
        + [
            ("Runbook execution", incident.get("runbook_execution_id") or "—"),
            ("Verified healthy", incident.get("verified_at", "unknown")),
            ("MTTR", mttr),
        ],
    )


def build_rung_failed(incident: dict[str, Any]) -> dict[str, Any]:
    return _attachment(
        "warning",
        f"⚠️ Not recovered — {incident.get('_rung_label', 'rung')}: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        _rung_pairs(incident)
        + [
            ("Failed stage", incident.get("failed_stage", "verification")),
            ("Runbook execution", incident.get("runbook_execution_id") or "—"),
            ("Escalating to", incident.get("_next_action", "unknown")),
        ],
    )


def build_rung_blocked(incident: dict[str, Any]) -> dict[str, Any]:
    return _attachment(
        "warning",
        f"⛔ Rung blocked — {incident.get('_rung_label', 'rung')}: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        _rung_pairs(incident)
        + [
            ("Reason", incident.get("_blocked_reason") or "guardrail"),
            ("Next step", incident.get("_next_action", "unknown")),
        ],
    )


def _attempts_table(incident: dict[str, Any]) -> dict[str, Any]:
    lines = []
    for i, attempt in enumerate(incident.get("attempts", []), start=1):
        lines.append(
            f"{i}. `{attempt.get('action', '?')}` "
            f"{attempt.get('started_at', '?')} → {attempt.get('finished_at', '?')} — "
            f"runbook: {attempt.get('runbook_execution_id', '—')} "
            f"({attempt.get('runbook_status', '—')}), "
            f"verified: {attempt.get('verified', False)}, "
            f"outcome: {attempt.get('outcome', '?')}"
        )
    return {
        "type": "section",
        "text": {"type": "mrkdwn", "text": "*Attempts:*\n" + "\n".join(lines or ["none"])},
    }


def build_paged(incident: dict[str, Any]) -> dict[str, Any]:
    expiry = incident.get("_cooldown_expires_epoch")
    expiry_text = (
        f"<!date^{expiry}^{{date_num}} {{time_secs}}|epoch {expiry}>"
        if expiry
        else "cooldown window"
    )
    kill_switch = incident.get("_kill_switch_param", "/selfheal/enabled")
    return _attachment(
        "danger",
        f"🚨 ESCALATED to human — automation exhausted: "
        f"{incident.get('alarm_name', 'unknown alarm')}",
        [
            ("Failure class", incident.get("failure_class", "unknown")),
            ("Alarm", incident.get("alarm_name", "unknown")),
            ("Detected", incident.get("detected_at", "unknown")),
            ("Incident", incident.get("incident_id", "unknown")),
            ("Current capacity", incident.get("_capacity", "unknown")),
            ("Target health", incident.get("_target_health", "unknown")),
        ],
        text=(
            "<!channel> 🚨 Self-healing exhausted its escalation ladder — "
            f"human response required for {incident.get('alarm_name', 'unknown alarm')} "
            f"(incident {incident.get('incident_id', 'unknown')})."
        ),
        extra_blocks=[
            _attempts_table(incident),
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"Automation is stopped for this target until {expiry_text}. "
                        "To suppress longer, flip the kill switch:\n"
                        f"`aws ssm put-parameter --name {kill_switch} "
                        '--value "false" --overwrite`'
                    ),
                },
            },
        ],
    )


def build_scaled_in(incident: dict[str, Any]) -> dict[str, Any]:
    return _attachment(
        "good",
        "✅ Scaled in to baseline after sustained recovery",
        [
            ("Capacity", "desired 2 → 1"),
            ("Recovery window", "met — no incidents, alarms OK, targets healthy"),
            ("Runbook execution", incident.get("runbook_execution_id") or "—"),
            ("Verified", incident.get("verified_at", "unknown")),
            ("Incident", incident.get("incident_id", "unknown")),
        ],
    )


def build_scale_in_failed(incident: dict[str, Any]) -> dict[str, Any]:
    return _attachment(
        "warning",
        "⚠️ Scale-in failed — capacity remains at 2 (no page)",
        [
            ("Failed stage", incident.get("failed_stage", "unknown")),
            ("Runbook execution", incident.get("runbook_execution_id") or "—"),
            ("Incident", incident.get("incident_id", "unknown")),
            ("Action required", "none urgent — next check retries after cooldown"),
        ],
    )


_BUILDERS = {
    "auto_resolved": build_auto_resolved,
    "failed": build_failed,
    "disabled": build_disabled,
    "loop_escalated": build_loop_escalated,
    "escalated_no_instances": build_escalated_no_instances,
    "rung_resolved": build_rung_resolved,
    "rung_failed": build_rung_failed,
    "rung_blocked": build_rung_blocked,
    "paged": build_paged,
    "scaled_in": build_scaled_in,
    "scale_in_failed": build_scale_in_failed,
}


def build_payload(outcome: str, incident: dict[str, Any]) -> dict[str, Any]:
    return _BUILDERS[outcome](incident)


def post(webhook_url: str, payload: dict[str, Any]) -> bool:
    """POST the payload to the Slack webhook. Returns True on 2xx, else False."""
    request = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=_POST_TIMEOUT_SECONDS) as response:
            return 200 <= response.status < 300
    except Exception:  # noqa: BLE001 — Slack failure must never break the flow (FR-011)
        logger.exception("Slack webhook post failed")
        return False
