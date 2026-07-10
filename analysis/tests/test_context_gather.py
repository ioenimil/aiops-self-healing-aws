"""Gathering rules: truncation, Insights poll timeout → gather_errors,
empty results, scaling-activity clipping (T010)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

from analysis import context_gather
from analysis.context_gather import (
    BUNDLE_MAX_BYTES,
    CAUSE_MAX_CHARS,
    LOG_LINE_MAX_CHARS,
    MAX_ACTIVITIES,
    AnalysisContext,
    LogLine,
)


def _insights_row(message: str, ts: str = "2026-07-08 11:58:01.000") -> list[dict]:
    return [
        {"field": "@timestamp", "value": ts},
        {"field": "@message", "value": message},
    ]


def test_alarm_fields_extracted(alarm_event):
    context = context_gather.alarm_fields(alarm_event)
    assert context.alarm_name == alarm_event["detail"]["alarmName"]
    assert context.alarm_description == "target 5xx rate above 5%"
    assert context.alarm_reason.startswith("Threshold crossed")
    assert context.state_changed_at == "2026-07-08T12:00:00.000+0000"


def test_log_lines_clipped_to_500_chars(alarm_event, cfg, deps):
    deps.get_insights_results = MagicMock(
        return_value={"status": "Complete", "results": [_insights_row("x" * 2000)]}
    )
    context = context_gather.gather(alarm_event, cfg, deps)
    assert len(context.error_logs) == 1
    assert len(context.error_logs[0].message) == LOG_LINE_MAX_CHARS
    assert not context.gather_errors


def test_bundle_truncated_to_24kb():
    context = AnalysisContext(
        alarm_name="a", alarm_description="d", alarm_reason="r",
        state_changed_at="t",
        error_logs=[LogLine(timestamp="ts", message="x" * 500) for _ in range(60)],
    )
    assert context.size_bytes() > BUNDLE_MAX_BYTES
    context.truncate_to_budget()
    assert context.size_bytes() <= BUNDLE_MAX_BYTES
    assert context.error_logs  # newest lines kept, oldest dropped


def test_insights_poll_timeout_becomes_gather_error(alarm_event, cfg, deps):
    deps.get_insights_results = MagicMock(
        return_value={"status": "Running", "results": []}
    )
    context = context_gather.gather(alarm_event, cfg, deps)
    assert context.error_logs == []
    assert any("error-log query failed" in error for error in context.gather_errors)


def test_insights_failed_status_becomes_gather_error(alarm_event, cfg, deps):
    deps.get_insights_results = MagicMock(
        return_value={"status": "Failed", "results": []}
    )
    context = context_gather.gather(alarm_event, cfg, deps)
    assert context.error_logs == []
    assert len(context.gather_errors) == 1


def test_empty_results_and_activities_flag_empty_bundle(alarm_event, cfg, deps):
    deps.get_insights_results = MagicMock(
        return_value={"status": "Complete", "results": []}
    )
    deps.describe_scaling_activities = MagicMock(return_value=[])
    context = context_gather.gather(alarm_event, cfg, deps)
    assert context.is_empty()
    assert not context.gather_errors


def test_scaling_activities_clipped_and_capped(alarm_event, cfg, deps):
    recent = datetime(2026, 7, 8, 11, 45, tzinfo=timezone.utc)
    deps.describe_scaling_activities = MagicMock(
        return_value=[
            {
                "StartTime": recent,
                "StatusCode": "Successful",
                "Description": f"activity {i}",
                "Cause": "c" * 1000,
            }
            for i in range(15)
        ]
    )
    context = context_gather.gather(alarm_event, cfg, deps)
    assert len(context.scaling_activities) == MAX_ACTIVITIES
    assert all(
        len(activity.cause) == CAUSE_MAX_CHARS
        for activity in context.scaling_activities
    )


def test_old_scaling_activities_excluded(alarm_event, cfg, deps):
    old = datetime(2026, 7, 8, 9, 0, tzinfo=timezone.utc)  # > 1 h before clock
    deps.describe_scaling_activities = MagicMock(
        return_value=[
            {"StartTime": old, "StatusCode": "Successful",
             "Description": "old", "Cause": "old"}
        ]
    )
    context = context_gather.gather(alarm_event, cfg, deps)
    assert context.scaling_activities == []


def test_scaling_activity_failure_becomes_gather_error(alarm_event, cfg, deps):
    deps.describe_scaling_activities = MagicMock(side_effect=RuntimeError("boom"))
    context = context_gather.gather(alarm_event, cfg, deps)
    assert any("scaling-activity" in error for error in context.gather_errors)
    assert context.error_logs  # log gathering unaffected
