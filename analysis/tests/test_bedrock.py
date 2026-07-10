"""Prompt assembly + response parsing per contracts/bedrock-prompt.md (T011)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from analysis import bedrock
from analysis.context_gather import AnalysisContext, LogLine, ScalingActivity
from analysis.tests.conftest import MODEL_ID, converse_response


def _context() -> AnalysisContext:
    return AnalysisContext(
        alarm_name="alarm-1",
        alarm_description="5xx rate high",
        alarm_reason="Threshold crossed",
        state_changed_at="2026-07-08T12:00:00Z",
        error_logs=[LogLine(timestamp="ts1", message='{"level":"ERROR"}')],
        scaling_activities=[
            ScalingActivity(
                start_time="ts2", status="Successful",
                description="Launching instance", cause="policy",
            )
        ],
        gather_errors=["insights timed out"],
    )


def test_user_message_contains_all_sections():
    message = bedrock.build_user_message(_context())
    assert "## Alarm" in message
    assert "name: alarm-1" in message
    assert "description: 5xx rate high" in message
    assert "reason: Threshold crossed" in message
    assert "state_changed_at: 2026-07-08T12:00:00Z" in message
    assert "## Error logs (last 1 error-level lines" in message
    assert 'ts1 {"level":"ERROR"}' in message
    assert "## Scaling activity (last hour; empty if none)" in message
    assert "ts2 [Successful] Launching instance — policy" in message
    assert "## Gathering caveats" in message
    assert "insights timed out" in message


def test_caveats_render_none_when_empty():
    context = _context()
    context.gather_errors = []
    assert bedrock.build_user_message(context).endswith("none")


def test_strict_json_parsed():
    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        return_value=converse_response()
    ))
    assert result["ok"]
    assert result["summary"]["confidence"] == "high"
    assert result["summary"]["root_cause"].startswith("Injected chaos fault")


def test_fenced_json_parsed():
    fenced = "```json\n" + json.dumps(
        {"root_cause": "rc", "confidence": "medium",
         "recommended_action": "ra", "evidence": ["e1"]}
    ) + "\n```"
    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        return_value=converse_response(text=fenced)
    ))
    assert result["ok"]
    assert result["summary"] == {
        "root_cause": "rc", "confidence": "medium",
        "recommended_action": "ra", "evidence": ["e1"],
    }


def test_malformed_response_falls_back_to_low_confidence():
    text = "The root cause is probably " + "x" * 2000
    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        return_value=converse_response(text=text)
    ))
    assert result["ok"]
    summary = result["summary"]
    assert summary["confidence"] == "low"
    assert summary["root_cause"] == text[:1200]
    assert summary["recommended_action"] == ""
    assert summary["evidence"] == []


def test_bad_confidence_coerced_to_low():
    text = json.dumps({"root_cause": "rc", "confidence": "certain",
                       "recommended_action": "", "evidence": []})
    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        return_value=converse_response(text=text)
    ))
    assert result["summary"]["confidence"] == "low"


def test_empty_response_is_failure():
    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        return_value=converse_response(text="   ")
    ))
    assert result == {"ok": False, "reason": "empty_response"}


def test_converse_exception_is_failure_with_reason():
    class ReadTimeoutError(Exception):
        pass

    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        side_effect=ReadTimeoutError("Read timed out")
    ))
    assert result == {"ok": False, "reason": "bedrock_timeout"}

    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        side_effect=RuntimeError("AccessDeniedException: no model access")
    ))
    assert result == {"ok": False, "reason": "model_access_denied"}

    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        side_effect=RuntimeError("boom")
    ))
    assert result == {"ok": False, "reason": "bedrock_error"}


def test_token_usage_extracted():
    result = bedrock.summarize(_context(), MODEL_ID, MagicMock(
        return_value=converse_response(in_tokens=4200, out_tokens=180)
    ))
    assert result["usage"] == {"input_tokens": 4200, "output_tokens": 180}
