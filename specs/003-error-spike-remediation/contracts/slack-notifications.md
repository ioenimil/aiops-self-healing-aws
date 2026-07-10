# Contract: Slack Notifications

**Component**: `remediation/slack.py` → Slack incoming webhook (`SLACK_WEBHOOK_URL`, sensitive Terraform input)

One message per incident outcome. All messages carry the `incident_id` and alarm name for correlation with the DynamoDB audit record. Payloads are Slack Block Kit JSON posted via HTTP POST; a non-2xx response or network error is logged and recorded as `notified=false` — it never fails the incident flow (FR-011).

## Message matrix

| Outcome | Emoji/tone | Required content |
|---------|-----------|------------------|
| `auto_resolved` | ✅ success | Incident timeline: detected_at → runbook started (instance IDs) → remediated_at → verified_at; computed detect→remediate duration (MTTR); alarm name; incident_id |
| `failed` | 🚨 escalation | What was attempted (runbook execution ID), which stage failed (runbook vs. verification timeout), timestamps so far, "human intervention required", incident_id |
| `disabled` | ⏸️ notice | "Self-healing is disabled (`/selfheal/enabled` ≠ true)" — alarm fired, **no action taken**, human response required; detected_at; incident_id |
| `loop_escalated` | 🔁 escalation | "Remediation loop suspected" — a remediation for this alarm/target ran at `<previous detected_at>` (< 15 min ago); no second restart performed; human investigation required; incident_id |
| `escalated_no_instances` | 🚨 escalation | Alarm fired but no in-service instances could be resolved from the ASG; no action taken; incident_id |

## Example payload shape (`auto_resolved`)

```json
{
  "blocks": [
    {"type": "header", "text": {"type": "plain_text", "text": "✅ Incident auto-resolved: <alarm_name>"}},
    {"type": "section", "fields": [
      {"type": "mrkdwn", "text": "*Detected:* 2026-07-07T12:03:00Z"},
      {"type": "mrkdwn", "text": "*Action:* restart runbook on i-0abc…, i-0def…"},
      {"type": "mrkdwn", "text": "*Remediated:* 2026-07-07T12:06:10Z"},
      {"type": "mrkdwn", "text": "*Verified healthy:* 2026-07-07T12:07:25Z"},
      {"type": "mrkdwn", "text": "*MTTR:* 3m 10s"},
      {"type": "mrkdwn", "text": "*Incident:* <incident_id>"}
    ]}
  ]
}
```

Other outcomes follow the same header + fields shape with the content from the matrix above. `test_slack.py` asserts the payload builders emit the required fields per outcome (exact copy text is not contractual; field presence is).
