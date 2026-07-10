"""Thin, injectable boto3 wrappers for the analysis Lambda.

Each function takes its client (or DynamoDB Table resource) as the first
argument so engine.py can be unit-tested with plain mocks — no moto, no
network (same pattern as remediation/aws.py). No retries or interpretation
here; the engine owns error semantics.
"""

from __future__ import annotations

from typing import Any


def get_parameter(ssm: Any, name: str) -> str:
    """Return the string value of an SSM parameter. Raises on any failure."""
    return ssm.get_parameter(Name=name)["Parameter"]["Value"]


def start_insights_query(
    logs: Any, log_group: str, start_epoch: int, end_epoch: int, query: str
) -> str:
    """Start a Logs Insights query; return the query id."""
    result = logs.start_query(
        logGroupName=log_group,
        startTime=start_epoch,
        endTime=end_epoch,
        queryString=query,
    )
    return result["queryId"]


def get_insights_results(logs: Any, query_id: str) -> dict[str, Any]:
    """Return {"status": ..., "results": [[{field, value}, ...], ...]}."""
    result = logs.get_query_results(queryId=query_id)
    return {"status": result.get("status"), "results": result.get("results", [])}


def describe_scaling_activities(
    autoscaling: Any, asg_name: str
) -> list[dict[str, Any]]:
    """Return the ASG's most recent scaling activities (newest first)."""
    result = autoscaling.describe_scaling_activities(
        AutoScalingGroupName=asg_name, MaxRecords=20
    )
    return result.get("Activities", [])


def converse(
    bedrock_runtime: Any, model_id: str, system_prompt: str, user_message: str
) -> dict[str, Any]:
    """One Bedrock Converse call (maxTokens/temperature per
    contracts/bedrock-prompt.md). Raises on any failure."""
    return bedrock_runtime.converse(
        modelId=model_id,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": [{"text": user_message}]}],
        inferenceConfig={"maxTokens": 500, "temperature": 0.2},
    )


def query_incident_window(
    table: Any, alarm_target: str, start_sk: str, end_sk: str
) -> dict[str, Any] | None:
    """Latest incident item for this alarm target with detected_at inside
    [start_sk, end_sk], or None."""
    result = table.query(
        KeyConditionExpression=(
            "alarm_target = :pk AND detected_at BETWEEN :lo AND :hi"
        ),
        ExpressionAttributeValues={
            ":pk": alarm_target,
            ":lo": start_sk,
            ":hi": end_sk,
        },
        ScanIndexForward=False,
        Limit=1,
    )
    items = result.get("Items", [])
    return items[0] if items else None


def update_incident_analysis(
    table: Any, alarm_target: str, detected_at: str, ai_analysis: dict[str, Any]
) -> None:
    """Set the ai_analysis map on the incident item — one attribute, so
    remediation-owned fields can never be overwritten (data-model.md)."""
    table.update_item(
        Key={"alarm_target": alarm_target, "detected_at": detected_at},
        UpdateExpression="SET ai_analysis = :analysis",
        ExpressionAttributeValues={":analysis": ai_analysis},
    )


def put_item(table: Any, item: dict[str, Any]) -> None:
    """Write the orphan analysis audit item (data-model.md fallback)."""
    table.put_item(Item=item)
