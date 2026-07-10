"""Thin, injectable boto3 wrappers for the remediation Lambda.

Each function takes its client (or DynamoDB Table resource) as the first
argument so decision.py can be unit-tested with plain mocks — no moto, no
network (research.md R9). No retries or interpretation here; the decision
layer owns error semantics.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

AUTOMATION_TERMINAL_STATUSES = {"Success", "Failed", "TimedOut", "Cancelled"}


def get_parameter(ssm: Any, name: str) -> str:
    """Return the string value of an SSM parameter. Raises on any failure."""
    return ssm.get_parameter(Name=name)["Parameter"]["Value"]


def query_latest_incident(table: Any, alarm_target: str) -> dict[str, Any] | None:
    """Return the most recent incident item for this alarm/target, or None."""
    result = table.query(
        KeyConditionExpression="alarm_target = :pk",
        ExpressionAttributeValues={":pk": alarm_target},
        ScanIndexForward=False,
        Limit=1,
    )
    items = result.get("Items", [])
    return items[0] if items else None


def put_incident(table: Any, item: dict[str, Any]) -> bool:
    """Conditionally create the incident item (concurrency guard, data-model.md).

    Returns False if an item with the same key already exists — a concurrent
    invocation claimed this incident.
    """
    try:
        table.put_item(
            Item=item,
            ConditionExpression=(
                "attribute_not_exists(alarm_target) AND attribute_not_exists(detected_at)"
            ),
        )
        return True
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def update_incident(
    table: Any, alarm_target: str, detected_at: str, fields: dict[str, Any]
) -> None:
    """Update the incident item with the given attribute values."""
    names = {f"#f{i}": key for i, key in enumerate(fields)}
    values = {f":v{i}": value for i, value in enumerate(fields.values())}
    expression = ", ".join(f"#f{i} = :v{i}" for i in range(len(fields)))
    table.update_item(
        Key={"alarm_target": alarm_target, "detected_at": detected_at},
        UpdateExpression=f"SET {expression}",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def describe_asg_instance_ids(autoscaling: Any, asg_name: str) -> list[str]:
    """Return the InService instance IDs of the ASG."""
    result = autoscaling.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name])
    groups = result.get("AutoScalingGroups", [])
    if not groups:
        return []
    return [
        instance["InstanceId"]
        for instance in groups[0].get("Instances", [])
        if instance.get("LifecycleState") == "InService"
    ]


def start_automation(
    ssm: Any, document_name: str, instance_ids: list[str], assume_role_arn: str
) -> str:
    """Start the restart runbook; return the Automation execution ID."""
    result = ssm.start_automation_execution(
        DocumentName=document_name,
        Parameters={
            "InstanceIds": instance_ids,
            "AutomationAssumeRole": [assume_role_arn],
        },
    )
    return result["AutomationExecutionId"]


def get_automation_status(ssm: Any, execution_id: str) -> str:
    """Return the Automation execution status (e.g. InProgress, Success, Failed)."""
    result = ssm.get_automation_execution(AutomationExecutionId=execution_id)
    return result["AutomationExecution"]["AutomationExecutionStatus"]


def get_incident(table: Any, alarm_target: str, detected_at: str) -> dict[str, Any] | None:
    """Return the exact incident item (continuation lookup), or None."""
    result = table.get_item(
        Key={"alarm_target": alarm_target, "detected_at": detected_at},
        ConsistentRead=True,
    )
    return result.get("Item")


def append_attempt(
    table: Any,
    alarm_target: str,
    detected_at: str,
    attempts: list[dict[str, Any]],
    fields: dict[str, Any],
) -> None:
    """Append rung attempt maps to the incident's attempts list and set the
    given top-level fields in one update (data-model.md attempts[])."""
    names = {"#attempts": "attempts"}
    values: dict[str, Any] = {":new_attempts": attempts, ":empty": []}
    sets = ["#attempts = list_append(if_not_exists(#attempts, :empty), :new_attempts)"]
    for i, (key, value) in enumerate(fields.items()):
        names[f"#f{i}"] = key
        values[f":v{i}"] = value
        sets.append(f"#f{i} = :v{i}")
    table.update_item(
        Key={"alarm_target": alarm_target, "detected_at": detected_at},
        UpdateExpression="SET " + ", ".join(sets),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def claim_continuation(
    table: Any, alarm_target: str, detected_at: str, expected_position: int
) -> bool:
    """Atomically claim one continuation rung. The condition (incident still
    open, ladder at the expected position, rung not yet claimed) makes a
    duplicated async delivery lose the claim and no-op
    (contracts/lambda-ladder-flow.md duplicate guard).
    """
    try:
        table.update_item(
            Key={"alarm_target": alarm_target, "detected_at": detected_at},
            UpdateExpression="SET rung_claimed = :claimed",
            ConditionExpression=(
                "#status = :open AND ladder_position = :position"
                " AND rung_claimed = :unclaimed"
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":claimed": True,
                ":unclaimed": False,
                ":open": "open",
                ":position": expected_position,
            },
        )
        return True
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def describe_asg_capacity(autoscaling: Any, asg_name: str) -> tuple[int, int]:
    """Return (desired capacity, in-service instance count) for the ASG."""
    result = autoscaling.describe_auto_scaling_groups(AutoScalingGroupNames=[asg_name])
    groups = result.get("AutoScalingGroups", [])
    if not groups:
        return (0, 0)
    in_service = sum(
        1
        for instance in groups[0].get("Instances", [])
        if instance.get("LifecycleState") == "InService"
    )
    return (int(groups[0]["DesiredCapacity"]), in_service)


def describe_alarm_states(cloudwatch: Any, alarm_names: list[str]) -> dict[str, str]:
    """Return {alarm name: state value} for the given alarms."""
    result = cloudwatch.describe_alarms(AlarmNames=alarm_names)
    return {
        alarm["AlarmName"]: alarm["StateValue"]
        for alarm in result.get("MetricAlarms", [])
    }


def invoke_self_async(lambda_client: Any, function_arn: str, payload: bytes) -> None:
    """Fire-and-forget async self-invocation (ladder continuation)."""
    lambda_client.invoke(
        FunctionName=function_arn,
        InvocationType="Event",
        Payload=payload,
    )


def start_capacity_automation(
    ssm: Any,
    document_name: str,
    asg_name: str,
    desired_capacity: int,
    assume_role_arn: str,
) -> str:
    """Start the set-asg-capacity runbook; return the Automation execution ID."""
    result = ssm.start_automation_execution(
        DocumentName=document_name,
        Parameters={
            "AsgName": [asg_name],
            "DesiredCapacity": [str(desired_capacity)],
            "AutomationAssumeRole": [assume_role_arn],
        },
    )
    return result["AutomationExecutionId"]


def describe_target_health(elbv2: Any, target_group_arn: str) -> list[str]:
    """Return the health state of every registered target (e.g. ['healthy', ...])."""
    result = elbv2.describe_target_health(TargetGroupArn=target_group_arn)
    return [
        description["TargetHealth"]["State"]
        for description in result.get("TargetHealthDescriptions", [])
    ]
