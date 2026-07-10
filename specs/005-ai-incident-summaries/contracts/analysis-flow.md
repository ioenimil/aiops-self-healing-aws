# Contract: Analysis Lambda Flow

## Trigger

EventBridge CloudWatch alarm state-change event (`detail-type: "CloudWatch Alarm State Change"`, `detail.state.value = "ALARM"`) — the **same rule/pattern** that triggers the remediation Lambda; the analysis Lambda is an independent target. Reserved concurrency 1; EventBridge target retry policy: `MaximumRetryAttempts = 0` (an incident gets at most one analysis — spec edge case on cost multiplication).

Input event shape (relevant subset):

```json
{
  "detail-type": "CloudWatch Alarm State Change",
  "detail": {
    "alarmName": "<name>",
    "configuration": {"description": "<alarm description>"},
    "state": {"value": "ALARM", "reason": "<threshold narrative>", "timestamp": "2026-07-08T12:00:00.000+0000"}
  }
}
```

## Flow (engine.run — pure, Deps-injected)

1. **Switches**: read `/selfheal/enabled` and `/selfheal/analysis-enabled`. Either ≠ `"true"` ⇒ write audit `status=skipped, reason=...`, return. No Slack.
2. **Settle delay**: sleep `SETTLE_SECONDS` (default 75) so app logs reach CloudWatch and remediation writes the incident item. (Lambda timeout 180 s accommodates this + budgets below.)
3. **Gather (best-effort, each step individually try/except → `gather_errors`)**:
   - alarm fields from the event (no API call);
   - Logs Insights query on `LOG_GROUP_NAME`, window `[state ts − 15 min, state ts + settle]`, `level="ERROR"` filter, `limit 50`, poll ≤ 30 s;
   - `DescribeScalingActivities` for `ASG_NAME`, last 1 h, ≤ 10.
   A totally empty gather still proceeds (model must say "no evidence" — FR-007).
4. **Bedrock**: build prompt (contracts/bedrock-prompt.md), `converse` with `maxTokens=500, temperature=0.2`, client read timeout 30 s. Parse per response contract.
5. **Slack**: post summary message (contracts/slack-ai-summary.md). On Bedrock/parse failure: post the "unavailable" note instead. `post()` never raises (same as remediation slack).
6. **Audit**: query incidents table for the latest incident item for this alarm within ±30 min of state ts; retry once after 30 s if absent; `UpdateItem` `ai_analysis` map, else write orphan item (data-model.md).
7. **Return** `{outcome: succeeded|failed|skipped, alarm_name, incident_id?}`; top-level exception handler forces `failed` + best-effort Slack note + best-effort audit — the handler never re-raises.

## Environment

| Var | Meaning | Default |
|---|---|---|
| `KILL_SWITCH_PARAM` | global kill switch | `/selfheal/enabled` |
| `ANALYSIS_SWITCH_PARAM` | analysis-only switch | `/selfheal/analysis-enabled` |
| `LOG_GROUP_NAME` | app log group | — (required) |
| `ASG_NAME` | app ASG | — (required) |
| `INCIDENTS_TABLE` | DynamoDB table | — (required) |
| `SLACK_WEBHOOK_URL` | webhook | — (required) |
| `BEDROCK_MODEL_ID` | model/inference-profile id | — (required) |
| `SETTLE_SECONDS` | pre-gather delay | `75` |
| `INSIGHTS_POLL_SECONDS` | max Insights wait | `30` |

## IAM (analysis role — least privilege)

- `bedrock:InvokeModel` on the specific model/inference-profile ARN(s)
- `logs:StartQuery`, `logs:GetQueryResults`, `logs:StopQuery` on the app log group ARN (`GetQueryResults` is not resource-scopable → `*` with justifying comment)
- `autoscaling:DescribeScalingActivities` (`*` — describe calls not resource-scopable; justifying comment)
- `dynamodb:Query`, `dynamodb:UpdateItem`, `dynamodb:PutItem` on the incidents table ARN
- `ssm:GetParameter` on the two switch parameter ARNs
- standard Lambda logging to its own log group

## Fail-open invariants (FR-004/FR-005)

- No code path in `remediation/` is modified by this feature (verified by diff in quickstart Scenario 3).
- Analysis Lambda failure modes (throttle, timeout, denied model access) affect only its own invocation.
- Lambda timeout 180 s is the hard ceiling on incident-processing time held open by analysis.
