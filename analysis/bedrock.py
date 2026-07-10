"""Bedrock Converse invocation: prompt assembly, one attempt, tolerant
response parsing (contracts/bedrock-prompt.md).

summarize() never raises — every failure mode collapses to a
{"ok": False, "reason": ...} result the engine turns into the
"analysis unavailable" path.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from analysis.context_gather import AnalysisContext

logger = logging.getLogger(__name__)

MAX_TOKENS = 500
TEMPERATURE = 0.2
FALLBACK_ROOT_CAUSE_MAX_CHARS = 1200
CONFIDENCE_VALUES = {"high", "medium", "low"}

SYSTEM_PROMPT = """You are an SRE incident analyst. You are given evidence from a single AWS
incident: a CloudWatch alarm, recent error-level application logs, and
recent Auto Scaling activity. Determine the probable root cause.

Rules:
- Base your analysis ONLY on the supplied evidence; quote short log
  fragments or timestamps as evidence. Never invent log lines.
- If the log excerpt is empty or irrelevant, say plainly that no
  application log evidence was found and set confidence to "low".
- Be concise: root_cause <= 120 words, suitable for a Slack message.
- Respond with ONLY a JSON object, no markdown fences:
  {"root_cause": str, "confidence": "high"|"medium"|"low",
   "recommended_action": str, "evidence": [str, ...]}"""


def build_user_message(context: AnalysisContext) -> str:
    """Assemble the user message exactly per contracts/bedrock-prompt.md."""
    log_lines = "\n".join(line.render() for line in context.error_logs)
    activity_lines = "\n".join(
        activity.render() for activity in context.scaling_activities
    )
    caveats = "\n".join(context.gather_errors) or "none"
    return (
        "## Alarm\n"
        f"name: {context.alarm_name}\n"
        f"description: {context.alarm_description}\n"
        f"reason: {context.alarm_reason}\n"
        f"state_changed_at: {context.state_changed_at}\n"
        "\n"
        f"## Error logs (last {len(context.error_logs)} error-level lines, "
        "newest first; empty if none)\n"
        f"{log_lines}\n"
        "\n"
        "## Scaling activity (last hour; empty if none)\n"
        f"{activity_lines}\n"
        "\n"
        "## Gathering caveats\n"
        f"{caveats}"
    )


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped[stripped.index("\n") + 1 :] if "\n" in stripped else ""
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def parse_response(text: str) -> dict[str, Any]:
    """Parse the model text into the summary contract. Never raises: a JSON
    parse failure demotes the whole text to root_cause at low confidence."""
    try:
        parsed = json.loads(_strip_fences(text))
        if not isinstance(parsed, dict):
            raise ValueError("not a JSON object")
    except (ValueError, TypeError):
        return {
            "root_cause": text.strip()[:FALLBACK_ROOT_CAUSE_MAX_CHARS],
            "confidence": "low",
            "recommended_action": "",
            "evidence": [],
        }

    confidence = parsed.get("confidence")
    if confidence not in CONFIDENCE_VALUES:
        confidence = "low"
    evidence = parsed.get("evidence")
    if not isinstance(evidence, list):
        evidence = []
    return {
        "root_cause": str(parsed.get("root_cause") or ""),
        "confidence": confidence,
        "recommended_action": str(parsed.get("recommended_action") or ""),
        "evidence": [str(item) for item in evidence],
    }


def _failure_reason(error: Exception) -> str:
    name = type(error).__name__
    text = f"{name}: {error}"
    if "AccessDenied" in text:
        return "model_access_denied"
    if "Timeout" in name or "timed out" in str(error).lower():
        return "bedrock_timeout"
    if "Throttling" in text or "TooManyRequests" in text:
        return "bedrock_throttled"
    return "bedrock_error"


def summarize(
    context: AnalysisContext,
    model_id: str,
    converse: Callable[[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    """One converse attempt (no retries — fail ⇒ "unavailable" note).

    Returns {"ok": True, "summary": {...}, "usage": {input_tokens, output_tokens}}
    or {"ok": False, "reason": str}.
    """
    user_message = build_user_message(context)
    try:
        response = converse(model_id, SYSTEM_PROMPT, user_message)
    except Exception as error:  # noqa: BLE001 — every failure becomes a reason
        logger.exception("bedrock converse failed")
        return {"ok": False, "reason": _failure_reason(error)}

    content = (
        (response.get("output") or {}).get("message") or {}
    ).get("content") or []
    text = "".join(block.get("text", "") for block in content)
    if not text.strip():
        return {"ok": False, "reason": "empty_response"}

    usage = response.get("usage") or {}
    return {
        "ok": True,
        "summary": parse_response(text),
        "usage": {
            "input_tokens": int(usage.get("inputTokens", 0)),
            "output_tokens": int(usage.get("outputTokens", 0)),
        },
    }
