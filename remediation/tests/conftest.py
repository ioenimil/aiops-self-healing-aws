"""Shared fixtures: a mocked Deps wired for the happy path, a controllable
clock, and canonical trigger events. Tests flip individual mocks per branch."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

# Allow `python -m pytest tests/` from remediation/ as well as from repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from remediation import decision

ALARM_NAME = "aiops-selfheal-target-5xx-rate"
CPU_ALARM_NAME = "aiops-selfheal-asg-cpu-high"
DETECTED_AT = "2026-07-07T12:03:00Z"


class FakeClock:
    """now() advances only when sleep() is called, so polling budgets are
    deterministic."""

    def __init__(self) -> None:
        self.current = datetime(2026, 7, 7, 12, 3, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def cfg() -> decision.Config:
    return decision.Config(
        kill_switch_param="/selfheal/enabled",
        incidents_table="incidents",
        runbook_name="restart-app",
        automation_role_arn="arn:aws:iam::123456789012:role/automation",
        asg_name="app-asg",
        target_group_arn=(
            "arn:aws:elasticloadbalancing:eu-west-1:123456789012:"
            "targetgroup/app/abc123"
        ),
        slack_webhook_url="https://hooks.slack.example/T/B/x",
        alarm_class_map={
            ALARM_NAME: "error_rate",
            CPU_ALARM_NAME: "saturation",
        },
        capacity_runbook_name="set-asg-capacity",
        lambda_arn="arn:aws:lambda:eu-west-1:123456789012:function:selfheal",
    )


@pytest.fixture
def deps(clock: FakeClock) -> decision.Deps:
    """Happy-path defaults: enabled kill switch, no prior incident, one
    instance, runbook succeeds, targets healthy, Slack delivers."""
    return decision.Deps(
        get_kill_switch=MagicMock(return_value="true"),
        query_latest_incident=MagicMock(return_value=None),
        put_incident=MagicMock(return_value=True),
        update_incident=MagicMock(),
        get_instance_ids=MagicMock(return_value=["i-0abc"]),
        start_automation=MagicMock(return_value="exec-123"),
        get_automation_status=MagicMock(return_value="Success"),
        get_target_states=MagicMock(return_value=["healthy"]),
        post_slack=MagicMock(return_value=True),
        sleep=clock.sleep,
        now=clock.now,
        get_incident=MagicMock(return_value=None),
        get_capacity=MagicMock(return_value=(1, 1)),
        describe_alarm_states=MagicMock(
            return_value={ALARM_NAME: "OK", CPU_ALARM_NAME: "OK"}
        ),
        invoke_self_async=MagicMock(),
        append_attempt=MagicMock(),
        claim_continuation=MagicMock(return_value=True),
        start_capacity_runbook=MagicMock(return_value="cap-exec-1"),
    )


@pytest.fixture
def alarm_event() -> dict[str, Any]:
    return {
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "detail": {
            "alarmName": ALARM_NAME,
            "state": {"value": "ALARM", "timestamp": DETECTED_AT},
            "previousState": {"value": "OK"},
        },
    }


@pytest.fixture
def cpu_alarm_event(alarm_event: dict[str, Any]) -> dict[str, Any]:
    event = dict(alarm_event)
    event["detail"] = dict(alarm_event["detail"], alarmName=CPU_ALARM_NAME)
    return event


@pytest.fixture
def continuation_event() -> dict[str, Any]:
    return {
        "source": "selfheal.continuation",
        "alarm_target": f"{ALARM_NAME}#targetgroup/app/abc123",
        "detected_at": DETECTED_AT,
        "ladder_position": 1,
    }


@pytest.fixture
def scale_in_event() -> dict[str, Any]:
    return {"source": "selfheal.scale-in-check"}


@pytest.fixture
def open_incident() -> dict[str, Any]:
    """A stored rung-0 error-rate incident awaiting its continuation."""
    return {
        "alarm_target": f"{ALARM_NAME}#targetgroup/app/abc123",
        "detected_at": DETECTED_AT,
        "incident_id": "inc-1",
        "alarm_name": ALARM_NAME,
        "failure_class": "error_rate",
        "status": "open",
        "ladder_position": 1,
        "attempts": [
            {
                "action": "restart_runbook",
                "started_at": DETECTED_AT,
                "finished_at": DETECTED_AT,
                "runbook_execution_id": "exec-123",
                "runbook_status": "Success",
                "verified": False,
                "outcome": "not_recovered",
            }
        ],
    }


def audit_writes(deps: decision.Deps) -> dict[str, Any]:
    """Merge the incident's put + all updates + attempt-append field writes
    into its final persisted view."""
    final: dict[str, Any] = {}
    if deps.put_incident.call_args_list:
        final.update(deps.put_incident.call_args_list[0].args[0])
    for call in deps.update_incident.call_args_list:
        final.update(call.args[2])
    for call in deps.append_attempt.call_args_list:
        final.update(call.args[3])
    return final


def appended_attempts(deps: decision.Deps) -> list[dict[str, Any]]:
    """All attempt maps appended to the incident item, in order."""
    attempts: list[dict[str, Any]] = []
    for call in deps.append_attempt.call_args_list:
        attempts.extend(call.args[2])
    return attempts
