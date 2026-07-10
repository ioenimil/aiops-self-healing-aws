"""Payload builders + never-raise post() per contracts/slack-ai-summary.md
(T012)."""

from __future__ import annotations

import json
import urllib.error
from unittest.mock import patch

from analysis import slack


def _blocks_text(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


DATA = {
    "alarm_name": "alarm-1",
    "incident_id": "inc-1",
    "confidence": "high",
    "model_id": "eu.anthropic.claude-haiku-4-5-20251001-v1:0",
    "analyzed_at": "2026-07-08T12:03:00Z",
    "root_cause": "Chaos fault injected.",
    "evidence": ["log line one", "x" * 500],
    "recommended_action": "Disable the fault.",
}


def test_ai_summary_payload_fields_and_sections():
    payload = slack.build_payload("ai_summary", DATA)
    attachment = payload["attachments"][0]
    assert attachment["color"] == "#6f42c1"
    text = _blocks_text(payload)
    assert "🧠 AI analysis — alarm-1" in text
    assert "*Incident:* inc-1" in text
    assert "*Confidence:* high" in text
    assert "*Model:*" in text
    assert "*Analyzed:* 2026-07-08T12:03:00Z" in text
    assert "*Probable root cause:*" in text
    assert "*Evidence:*" in text
    assert "*Recommended action:*" in text
    # evidence lines clipped to 200 chars
    assert "x" * 201 not in text


def test_ai_summary_omits_empty_evidence_and_action():
    data = dict(DATA, evidence=[], recommended_action="", incident_id=None)
    text = _blocks_text(slack.build_payload("ai_summary", data))
    assert "*Evidence:*" not in text
    assert "*Recommended action:*" not in text
    assert "*Incident:* unknown" in text


def test_ai_unavailable_payload():
    payload = slack.build_payload(
        "ai_unavailable",
        {"alarm_name": "alarm-1", "incident_id": None, "reason": "bedrock_timeout"},
    )
    attachment = payload["attachments"][0]
    assert attachment["color"] == "warning"
    text = _blocks_text(payload)
    assert "🧠 AI analysis unavailable — alarm-1" in text
    assert "*Reason:* bedrock_timeout" in text
    assert "Remediation was not affected" in text


def test_post_returns_false_and_never_raises_on_http_error():
    with patch(
        "urllib.request.urlopen",
        side_effect=urllib.error.HTTPError("u", 500, "boom", None, None),
    ):
        assert slack.post("https://hooks.slack.example/x", {"text": "hi"}) is False

    with patch("urllib.request.urlopen", side_effect=OSError("network down")):
        assert slack.post("https://hooks.slack.example/x", {"text": "hi"}) is False
