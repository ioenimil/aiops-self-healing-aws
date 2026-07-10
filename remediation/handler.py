"""Lambda entrypoint: EventBridge alarm / continuation / scale-in-check
event → guarded decision flow.

Binds the real boto3 clients and Slack sender into decision.Deps; all
decision logic (and its tests) live in decision.py, which dispatches on the
event shape (contracts/lambda-ladder-flow.md).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any

import boto3

from remediation import aws, decision, slack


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


def _config_from_env() -> decision.Config:
    return decision.Config(
        kill_switch_param=os.environ.get("KILL_SWITCH_PARAM", "/selfheal/enabled"),
        incidents_table=os.environ["INCIDENTS_TABLE"],
        runbook_name=os.environ["RUNBOOK_NAME"],
        automation_role_arn=os.environ["AUTOMATION_ROLE_ARN"],
        asg_name=os.environ["ASG_NAME"],
        target_group_arn=os.environ["TARGET_GROUP_ARN"],
        slack_webhook_url=os.environ["SLACK_WEBHOOK_URL"],
        cooldown_seconds=int(os.environ.get("COOLDOWN_SECONDS", "900")),
        verify_timeout_seconds=int(os.environ.get("VERIFY_TIMEOUT_SECONDS", "300")),
        alarm_class_map=json.loads(os.environ.get("ALARM_CLASS_MAP", "{}")),
        capacity_runbook_name=os.environ.get("CAPACITY_RUNBOOK_NAME", ""),
        lambda_arn=os.environ.get("LAMBDA_ARN", ""),
        scale_in_recovery_seconds=int(
            os.environ.get("SCALE_IN_RECOVERY_SECONDS", "900")
        ),
    )


def _deps(cfg: decision.Config) -> decision.Deps:
    ssm = boto3.client("ssm")
    autoscaling = boto3.client("autoscaling")
    elbv2 = boto3.client("elbv2")
    cloudwatch = boto3.client("cloudwatch")
    lambda_client = boto3.client("lambda")
    table = boto3.resource("dynamodb").Table(cfg.incidents_table)

    return decision.Deps(
        get_kill_switch=lambda: aws.get_parameter(ssm, cfg.kill_switch_param),
        query_latest_incident=lambda pk: aws.query_latest_incident(table, pk),
        put_incident=lambda item: aws.put_incident(table, item),
        update_incident=lambda pk, sk, fields: aws.update_incident(table, pk, sk, fields),
        get_instance_ids=lambda: aws.describe_asg_instance_ids(autoscaling, cfg.asg_name),
        start_automation=lambda ids: aws.start_automation(
            ssm, cfg.runbook_name, ids, cfg.automation_role_arn
        ),
        get_automation_status=lambda execution_id: aws.get_automation_status(
            ssm, execution_id
        ),
        get_target_states=lambda: aws.describe_target_health(
            elbv2, cfg.target_group_arn
        ),
        post_slack=lambda payload: slack.post(cfg.slack_webhook_url, payload),
        sleep=time.sleep,
        now=lambda: datetime.now(timezone.utc),
        get_incident=lambda pk, sk: aws.get_incident(table, pk, sk),
        get_capacity=lambda: aws.describe_asg_capacity(autoscaling, cfg.asg_name),
        describe_alarm_states=lambda names: aws.describe_alarm_states(
            cloudwatch, names
        ),
        invoke_self_async=lambda payload: aws.invoke_self_async(
            lambda_client, cfg.lambda_arn, json.dumps(payload).encode("utf-8")
        ),
        append_attempt=lambda pk, sk, attempts, fields: aws.append_attempt(
            table, pk, sk, attempts, fields
        ),
        claim_continuation=lambda pk, sk, position: aws.claim_continuation(
            table, pk, sk, position
        ),
        start_capacity_runbook=lambda desired: aws.start_capacity_automation(
            ssm,
            cfg.capacity_runbook_name,
            cfg.asg_name,
            desired,
            cfg.automation_role_arn,
        ),
    )


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    _configure_logging()
    cfg = _config_from_env()
    result = decision.run(event, cfg, _deps(cfg))
    logging.getLogger(__name__).info(
        "invocation complete",
        extra={"incident_id": result.get("incident_id"), "outcome": result.get("outcome")},
    )
    return result
