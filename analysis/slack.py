"""Slack follow-up messages for AI analysis outcomes
(contracts/slack-ai-summary.md).

Colored-attachment style and never-raise post() semantics mirror
remediation/slack.py — a Slack failure flips posted_to_slack, never the
analysis outcome. `skipped` sends nothing by design (research.md R8).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

_POST_TIMEOUT_SECONDS = 10
_EVIDENCE_LINE_MAX_CHARS = 200

AI_SUMMARY_COLOR = "#6f42c1"  # distinct from good/warning/danger (contract)


def _fields(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "type": "section",
        "fields": [
            {"type": "mrkdwn", "text": f"*{label}:* {value}"} for label, value in pairs
        ],
    }


def _section(text: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def _attachment(
    color: str, header: str, pairs: list[tuple[str, str]],
    extra_blocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": header}},
        _fields(pairs),
    ]
    if extra_blocks:
        blocks.extend(extra_blocks)
    return {"attachments": [{"color": color, "blocks": blocks}]}


def build_ai_summary(data: dict[str, Any]) -> dict[str, Any]:
    extra: list[dict[str, Any]] = [
        _section(f"*Probable root cause:*\n{data.get('root_cause', '')}")
    ]
    evidence = data.get("evidence") or []
    if evidence:
        bullet_lines = "\n".join(
            f"• {str(item)[:_EVIDENCE_LINE_MAX_CHARS]}" for item in evidence
        )
        extra.append(_section(f"*Evidence:*\n{bullet_lines}"))
    if data.get("recommended_action"):
        extra.append(
            _section(f"*Recommended action:*\n{data['recommended_action']}")
        )
    return _attachment(
        AI_SUMMARY_COLOR,
        f"🧠 AI analysis — {data.get('alarm_name', 'unknown alarm')}",
        [
            ("Incident", data.get("incident_id") or "unknown"),
            ("Confidence", data.get("confidence", "low")),
            ("Model", data.get("model_id", "unknown")),
            ("Analyzed", data.get("analyzed_at", "unknown")),
        ],
        extra_blocks=extra,
    )


def build_ai_unavailable(data: dict[str, Any]) -> dict[str, Any]:
    return _attachment(
        "warning",
        f"🧠 AI analysis unavailable — {data.get('alarm_name', 'unknown alarm')}",
        [
            ("Incident", data.get("incident_id") or "unknown"),
            ("Reason", data.get("reason", "unknown")),
        ],
        extra_blocks=[
            _section("Remediation was not affected; see the incident messages above.")
        ],
    )


_BUILDERS = {
    "ai_summary": build_ai_summary,
    "ai_unavailable": build_ai_unavailable,
}


def build_payload(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    return _BUILDERS[kind](data)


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
    except Exception:  # noqa: BLE001 — Slack failure must never break the flow
        logger.exception("Slack webhook post failed")
        return False
