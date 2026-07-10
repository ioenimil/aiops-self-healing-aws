"""Lambda entrypoint: EventBridge alarm state-change event → analysis flow.

Binds the real boto3 clients and Slack sender into engine.Deps; all
orchestration logic (and its tests) live in engine.py
(contracts/analysis-flow.md). JSON logging mirrors remediation/handler.py.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from analysis import aws, engine, slack

# One attempt with a 30 s read timeout — a slow model call becomes an
# "unavailable" note, never a Lambda timeout (contracts/bedrock-prompt.md).
_BEDROCK_BOTO_CONFIG = BotoConfig(
    read_timeout=30,
    connect_timeout=10,
    retries={"total_max_attempts": 1},
)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        for key in ("incident_id", "outcome"):
            if hasattr(record, key):
                entry[key] = getattr(record, key)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def _configure_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for existing in root.handlers:
        existing.setFormatter(_JsonFormatter())
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        root.addHandler(handler)


def _config_from_env() -> engine.Config:
    return engine.Config(
        kill_switch_param=os.environ.get("KILL_SWITCH_PARAM", "/selfheal/enabled"),
        analysis_switch_param=os.environ.get(
            "ANALYSIS_SWITCH_PARAM", "/selfheal/analysis-enabled"
        ),
        log_group_name=os.environ["LOG_GROUP_NAME"],
        asg_name=os.environ["ASG_NAME"],
        incidents_table=os.environ["INCIDENTS_TABLE"],
        slack_webhook_url=os.environ["SLACK_WEBHOOK_URL"],
        bedrock_model_id=os.environ["BEDROCK_MODEL_ID"],
        target_group_arn=os.environ["TARGET_GROUP_ARN"],
        settle_seconds=int(os.environ.get("SETTLE_SECONDS", "75")),
        insights_poll_seconds=int(os.environ.get("INSIGHTS_POLL_SECONDS", "30")),
    )


def _deps(cfg: engine.Config) -> engine.Deps:
    ssm = boto3.client("ssm")
    logs = boto3.client("logs")
    autoscaling = boto3.client("autoscaling")
    bedrock_runtime = boto3.client("bedrock-runtime", config=_BEDROCK_BOTO_CONFIG)
    table = boto3.resource("dynamodb").Table(cfg.incidents_table)

    return engine.Deps(
        get_parameter=lambda name: aws.get_parameter(ssm, name),
        start_insights_query=lambda group, start, end, query: aws.start_insights_query(
            logs, group, start, end, query
        ),
        get_insights_results=lambda query_id: aws.get_insights_results(logs, query_id),
        describe_scaling_activities=lambda asg: aws.describe_scaling_activities(
            autoscaling, asg
        ),
        converse=lambda model_id, system, user: aws.converse(
            bedrock_runtime, model_id, system, user
        ),
        query_incident_window=lambda pk, lo, hi: aws.query_incident_window(
            table, pk, lo, hi
        ),
        update_incident_analysis=lambda pk, sk, analysis: aws.update_incident_analysis(
            table, pk, sk, analysis
        ),
        put_item=lambda item: aws.put_item(table, item),
        post_slack=lambda payload: slack.post(cfg.slack_webhook_url, payload),
        sleep=time.sleep,
        now=lambda: datetime.now(timezone.utc),
    )


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    _configure_logging()
    cfg = _config_from_env()
    result = engine.run(event, cfg, _deps(cfg))
    logging.getLogger(__name__).info(
        "invocation complete",
        extra={
            "incident_id": result.get("incident_id"),
            "outcome": result.get("outcome"),
        },
    )
    return result
