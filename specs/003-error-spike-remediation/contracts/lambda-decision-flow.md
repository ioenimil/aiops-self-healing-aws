# Contract: Remediation Lambda Decision Flow

**Component**: `remediation/handler.py` + `remediation/decision.py`

## Trigger event (input)

EventBridge → Lambda, CloudWatch Alarm State Change (rule pre-filters to `state.value == "ALARM"` for the single 5xx-rate alarm):

```json
{
  "source": "aws.cloudwatch",
  "detail-type": "CloudWatch Alarm State Change",
  "detail": {
    "alarmName": "<project>-target-5xx-rate",
    "state": { "value": "ALARM", "timestamp": "2026-07-07T12:03:00.000+0000" },
    "previousState": { "value": "OK" }
  }
}
```

`detected_at` = `detail.state.timestamp` (normalized to ISO-8601 UTC). Events missing `alarmName` or with `state.value != "ALARM"` are logged and ignored (defense in depth behind the rule filter).

## Environment (configuration)

| Env var | Meaning | Default |
|---------|---------|---------|
| `KILL_SWITCH_PARAM` | SSM parameter name | `/selfheal/enabled` |
| `INCIDENTS_TABLE` | DynamoDB table name | (required) |
| `RUNBOOK_NAME` | SSM Automation document name | (required) |
| `AUTOMATION_ROLE_ARN` | assume-role passed to the runbook | (required) |
| `ASG_NAME` | ASG to resolve instance IDs from | (required) |
| `TARGET_GROUP_ARN` | for DescribeTargetHealth verification | (required) |
| `SLACK_WEBHOOK_URL` | incoming webhook | (required, sensitive) |
| `COOLDOWN_SECONDS` | idempotency window | `900` |
| `VERIFY_TIMEOUT_SECONDS` | recovery-verification budget | `300` |

## Decision sequence (constitutional order — MUST NOT be reordered)

1. **Kill switch**: read `KILL_SWITCH_PARAM`. Value ≠ `"true"`, missing, or read error ⇒ write audit item (`action=none_disabled`, `outcome=disabled`), notify Slack "automation disabled", **stop**.
2. **Cooldown**: query latest item for PK `alarm_target`. If an item with `action=restart_runbook` exists with `detected_at` within `COOLDOWN_SECONDS` ⇒ write audit item (`outcome=loop_escalated`), notify Slack "remediation loop suspected", **stop**. If clear, conditional-put this incident's item; a conditional-check failure means a concurrent invocation already claimed this incident ⇒ treat as `loop_escalated` (escalate to Slack, **stop**).
3. **Resolve targets**: in-service instance IDs from `ASG_NAME`. Zero ⇒ `outcome=escalated_no_instances`, Slack escalation, **stop**.
4. **Execute runbook**: `ssm:StartAutomationExecution(RUNBOOK_NAME, {InstanceIds, AutomationAssumeRole})`; poll `GetAutomationExecution` until terminal. Failure ⇒ `verified=false, outcome=failed`, Slack escalation, **stop**. Success ⇒ record `remediated_at`.
5. **Verify recovery**: poll `elbv2:DescribeTargetHealth(TARGET_GROUP_ARN)` every ~15 s until all targets `healthy`, budget `VERIFY_TIMEOUT_SECONDS`. Timeout ⇒ `verified=false, outcome=failed`, Slack escalation. Success ⇒ `verified=true, outcome=auto_resolved`.
6. **Record + notify**: audit item updated with final fields **before** the Slack post; Slack failure is caught, logged, and reflected as `notified=false` — it never raises past the audit write.

## Outputs

- Return value: `{"incident_id": ..., "outcome": ...}` (for logs/tests; no downstream consumer).
- Side effects: exactly one DynamoDB incident item and exactly one Slack message per invocation (unless the duplicate-event conditional-put path stops early).

## Required IAM (least privilege)

| Action | Resource |
|--------|----------|
| `ssm:GetParameter` | kill-switch parameter ARN |
| `dynamodb:Query`, `GetItem`, `PutItem`, `UpdateItem` | incidents table ARN |
| `ssm:StartAutomationExecution` | document ARN (all versions: `.../automation-definition/<name>:*`) |
| `ssm:GetAutomationExecution` | `*` (API does not support resource-level scoping — justifying comment required) |
| `iam:PassRole` | automation role ARN only |
| `autoscaling:DescribeAutoScalingGroups` | `*` (describe-only, no resource-level support — justifying comment required) |
| `elasticloadbalancing:DescribeTargetHealth` | `*` (describe-only, no resource-level support — justifying comment required) |
| logs (via `AWSLambdaBasicExecutionRole` equivalent, scoped to its log group) | own log group |

## Testable branches (unit-test contract, mocked AWS clients)

kill switch disabled · kill switch unreadable (fail-safe) · cooldown hit ⇒ loop escalation · happy path ⇒ auto_resolved with full timeline · runbook failure ⇒ failed · verification timeout ⇒ failed · zero instances ⇒ escalated · Slack post failure ⇒ audit still written, `notified=false`.
