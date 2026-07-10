"""Payload-builder contract tests (contracts/slack-notifications.md): field
presence per outcome is contractual, copy text is not. post() must swallow
all errors (FR-011)."""

from __future__ import annotations

import urllib.error
from unittest.mock import patch

import pytest

from remediation import slack

INCIDENT = {
    "incident_id": "b2c3d4",
    "alarm_name": "aiops-selfheal-target-5xx-rate",
    "detected_at": "2026-07-07T12:03:00Z",
    "remediated_at": "2026-07-07T12:06:10Z",
    "verified_at": "2026-07-07T12:07:25Z",
    "instance_ids": ["i-0abc", "i-0def"],
    "runbook_execution_id": "exec-123",
    "failed_stage": "verification timed out",
    "previous_detected_at": "2026-07-07T11:55:00Z",
}


LADDER_INCIDENT = {
    **INCIDENT,
    "failure_class": "error_rate",
    "_rung_label": "attempt 2/3: scale_out_runbook",
    "_next_action": "page_human",
    "_blocked_reason": "already at maximum capacity (desired=2)",
    "_capacity": "desired 2, in service 2",
    "_target_health": "unhealthy, healthy",
    "_cooldown_expires_epoch": 1783768800,
    "_kill_switch_param": "/selfheal/enabled",
    "attempts": [
        {
            "action": "restart_runbook",
            "started_at": "2026-07-07T12:03:30Z",
            "finished_at": "2026-07-07T12:07:00Z",
            "runbook_execution_id": "exec-123",
            "runbook_status": "Success",
            "verified": False,
            "outcome": "not_recovered",
        },
        {
            "action": "scale_out_runbook",
            "started_at": "2026-07-07T12:07:10Z",
            "finished_at": "2026-07-07T12:14:00Z",
            "runbook_execution_id": "cap-exec-1",
            "runbook_status": "Failed",
            "verified": False,
            "outcome": "not_recovered",
        },
    ],
}


def _texts(payload: dict) -> str:
    chunks = []
    if "text" in payload:
        chunks.append(payload["text"])
    blocks = list(payload.get("blocks", []))
    for attachment in payload.get("attachments", []):
        blocks.extend(attachment.get("blocks", []))
    for block in blocks:
        if "text" in block:
            text = block["text"]
            chunks.append(text["text"] if isinstance(text, dict) else text)
        for field in block.get("fields", []):
            chunks.append(field["text"])
    return "\n".join(chunks)


@pytest.mark.parametrize(
    ("outcome", "required"),
    [
        (
            "auto_resolved",
            ["12:03:00Z", "i-0abc", "12:06:10Z", "12:07:25Z", "3m 10s", "b2c3d4"],
        ),
        ("failed", ["exec-123", "verification timed out", "12:03:00Z", "b2c3d4"]),
        ("disabled", ["/selfheal/enabled", "NO action taken", "12:03:00Z", "b2c3d4"]),
        ("loop_escalated", ["11:55:00Z", "NO second restart", "b2c3d4"]),
        ("escalated_no_instances", ["no action taken", "b2c3d4"]),
    ],
)
def test_builders_emit_required_fields(outcome: str, required: list[str]):
    payload = slack.build_payload(outcome, INCIDENT)
    text = _texts(payload)
    assert INCIDENT["alarm_name"] in text
    for fragment in required:
        assert fragment in text, f"{outcome} payload missing {fragment!r}"


@pytest.mark.parametrize(
    ("payload_type", "color", "required"),
    [
        (
            "rung_resolved",
            "good",
            ["attempt 2/3: scale_out_runbook", "error_rate", "exec-123", "b2c3d4"],
        ),
        (
            "rung_failed",
            "warning",
            ["attempt 2/3: scale_out_runbook", "page_human", "b2c3d4"],
        ),
        (
            "rung_blocked",
            "warning",
            ["attempt 2/3", "maximum capacity", "page_human", "b2c3d4"],
        ),
        (
            "scaled_in",
            "good",
            ["desired 2 → 1", "exec-123", "b2c3d4"],
        ),
        (
            "scale_in_failed",
            "warning",
            ["verification timed out", "b2c3d4"],
        ),
    ],
)
def test_ladder_builders_emit_required_fields(
    payload_type: str, color: str, required: list[str]
):
    payload = slack.build_payload(payload_type, LADDER_INCIDENT)
    assert payload["attachments"][0]["color"] == color
    text = _texts(payload)
    for fragment in required:
        assert fragment in text, f"{payload_type} payload missing {fragment!r}"


def test_paged_payload_carries_full_incident_context():
    payload = slack.build_payload("paged", LADDER_INCIDENT)
    # The channel mention must be in the top-level text to notify (FR-007).
    assert payload["text"].startswith("<!channel>")
    assert payload["attachments"][0]["color"] == "danger"
    text = _texts(payload)
    for fragment in [
        "b2c3d4",  # incident_id
        "error_rate",
        "aiops-selfheal-target-5xx-rate",
        "12:03:00Z",  # detected_at
        "restart_runbook",  # attempt 1 in the attempts table
        "scale_out_runbook",  # attempt 2
        "exec-123",
        "cap-exec-1",
        "desired 2, in service 2",
        "unhealthy, healthy",
        "1783768800",  # cooldown expiry timestamp
        "/selfheal/enabled",  # kill switch snippet
    ]:
        assert fragment in text, f"paged payload missing {fragment!r}"


def test_auto_resolved_computes_mttr():
    text = _texts(slack.build_payload("auto_resolved", INCIDENT))
    assert "*MTTR:* 3m 10s" in text


def test_post_returns_true_on_2xx():
    with patch("urllib.request.urlopen") as urlopen:
        urlopen.return_value.__enter__.return_value.status = 200
        assert slack.post("https://hooks.slack.example/x", {"blocks": []}) is True


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError("u", 500, "boom", {}, None),
        urllib.error.URLError("dns failure"),
        TimeoutError("timed out"),
    ],
)
def test_post_swallows_errors(error: Exception):
    with patch("urllib.request.urlopen", side_effect=error):
        assert slack.post("https://hooks.slack.example/x", {"blocks": []}) is False
