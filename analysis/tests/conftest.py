"""Shared fixtures: a mocked Deps wired for the happy path, a controllable
clock, and the canonical alarm event. Tests flip individual mocks per branch
(same style as remediation/tests/conftest.py)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

# Allow `python -m pytest tests/` from analysis/ as well as from repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest

from analysis import engine

ALARM_NAME = "aiops-selfheal-target-5xx-rate"
STATE_CHANGED_AT = "2026-07-08T12:00:00.000+0000"
MODEL_ID = "eu.anthropic.claude-haiku-4-5-20251001-v1:0"

SUMMARY_JSON = json.dumps(
    {
        "root_cause": "Injected chaos fault raised the 5xx rate.",
        "confidence": "high",
        "recommended_action": "Disable the chaos fault.",
        "evidence": ["2026-07-08T11:58:01Z chaos error injected"],
    }
)


class FakeClock:
    """now() advances only when sleep() is called, so polling budgets are
    deterministic."""

    def __init__(self) -> None:
        self.current = datetime(2026, 7, 8, 12, 1, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def cfg() -> engine.Config:
    return engine.Config(
        kill_switch_param="/selfheal/enabled",
        analysis_switch_param="/selfheal/analysis-enabled",
        log_group_name="/aiops/app",
        asg_name="app-asg",
        incidents_table="incidents",
        slack_webhook_url="https://hooks.slack.example/T/B/x",
        bedrock_model_id=MODEL_ID,
        target_group_arn=(
            "arn:aws:elasticloadbalancing:eu-west-1:123456789012:"
            "targetgroup/app/abc123"
        ),
        settle_seconds=75,
        insights_poll_seconds=30,
    )


def converse_response(text: str = SUMMARY_JSON, in_tokens: int = 4000,
                      out_tokens: int = 200) -> dict[str, Any]:
    return {
        "output": {"message": {"content": [{"text": text}]}},
        "usage": {"inputTokens": in_tokens, "outputTokens": out_tokens},
    }


@pytest.fixture
def incident_item() -> dict[str, Any]:
    return {
        "alarm_target": f"{ALARM_NAME}#targetgroup/app/abc123",
        "detected_at": "2026-07-08T12:00:00Z",
        "incident_id": "inc-1",
        "alarm_name": ALARM_NAME,
        "status": "open",
    }


@pytest.fixture
def deps(clock: FakeClock, incident_item: dict[str, Any]) -> engine.Deps:
    """Happy-path defaults: both switches on, Insights returns one error
    line, one scaling activity, Bedrock returns valid JSON, the incident
    item is found, Slack delivers."""
    return engine.Deps(
        get_parameter=MagicMock(return_value="true"),
        start_insights_query=MagicMock(return_value="query-1"),
        get_insights_results=MagicMock(
            return_value={
                "status": "Complete",
                "results": [
                    [
                        {"field": "@timestamp", "value": "2026-07-08 11:58:01.000"},
                        {
                            "field": "@message",
                            "value": '{"level": "ERROR", "message": "chaos error injected"}',
                        },
                    ]
                ],
            }
        ),
        describe_scaling_activities=MagicMock(
            return_value=[
                {
                    "StartTime": datetime(2026, 7, 8, 11, 30, tzinfo=timezone.utc),
                    "StatusCode": "Successful",
                    "Description": "Launching a new EC2 instance",
                    "Cause": "a scaling policy fired",
                }
            ]
        ),
        converse=MagicMock(return_value=converse_response()),
        query_incident_window=MagicMock(return_value=incident_item),
        update_incident_analysis=MagicMock(),
        put_item=MagicMock(),
        post_slack=MagicMock(return_value=True),
        sleep=clock.sleep,
        now=clock.now,
    )


@pytest.fixture
def alarm_event() -> dict[str, Any]:
    return {
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "detail": {
            "alarmName": ALARM_NAME,
            "configuration": {"description": "target 5xx rate above 5%"},
            "state": {
                "value": "ALARM",
                "reason": "Threshold crossed: 3 of 5 datapoints",
                "timestamp": STATE_CHANGED_AT,
            },
        },
    }
