# Data Model: Automated Detection and Guarded Remediation of Error Spikes

**Feature**: 003-error-spike-remediation | **Date**: 2026-07-07

## Incident record (DynamoDB table `<project>-selfheal-incidents`)

One item per triggered remediation decision, regardless of outcome. Doubles as the cooldown/idempotency marker (see research.md R4).

| Attribute | Type | Notes |
|-----------|------|-------|
| `alarm_target` | S (**PK**) | `<alarm_name>#<target_group_arn_suffix>` — the alarm/target identity the cooldown is keyed on |
| `detected_at` | S (**SK**) | ISO-8601 UTC of the alarm state-change time from the trigger event |
| `incident_id` | S | UUID for cross-referencing Slack messages and logs |
| `alarm_name` | S | denormalized for readability |
| `action` | S | `restart_runbook` \| `none_disabled` \| `none_loop_suspected` \| `none_no_instances` |
| `runbook_execution_id` | S? | SSM Automation execution ID (present only when action = `restart_runbook`) |
| `instance_ids` | L\<S\>? | instances passed to the runbook |
| `remediated_at` | S? | ISO-8601 when the runbook execution completed successfully |
| `verified` | BOOL | whether recovery verification succeeded |
| `verified_at` | S? | ISO-8601 when verification concluded |
| `outcome` | S | `auto_resolved` \| `failed` \| `disabled` \| `loop_escalated` \| `escalated_no_instances` |
| `notified` | BOOL | whether the Slack post succeeded (FR-011: audit never depends on this) |
| `ttl` | N | epoch seconds, now + 90 days |

**Billing**: on-demand (PAY_PER_REQUEST). **No GSI** — cooldown lookup is `Query(PK, ScanIndexForward=False, Limit=1)`.

### Validation rules

- Item is created with a conditional put (`attribute_not_exists(alarm_target) AND attribute_not_exists(detected_at)`) **before** any remediation action, then updated as the flow progresses — this is the concurrency guard.
- `outcome` is written exactly once, at flow end; every code path (including exceptions) must set it.
- MTTR = `remediated_at − detected_at`, computable for every `auto_resolved` item (SC-005).

### State transitions

```text
detected ──kill switch off/unreadable──────────────► outcome=disabled
detected ──remediation < 15 min ago for same PK────► outcome=loop_escalated
detected ──no in-service instances─────────────────► outcome=escalated_no_instances
detected ──guards pass──► action=restart_runbook
              ├─ runbook fails ────────────────────► verified=false, outcome=failed
              ├─ verification times out ───────────► verified=false, outcome=failed
              └─ targets healthy in window ────────► verified=true,  outcome=auto_resolved
```

## Kill switch (SSM Parameter)

- **Name**: `/selfheal/enabled` · **Type**: String · **Values**: `"true"` | `"false"` (anything else, missing, or unreadable ⇒ treated as disabled)
- Terraform-created with value `"true"`; `lifecycle.ignore_changes = [value]` so operator flips don't cause drift.

## Restart runbook (SSM Automation document)

- **Source of truth**: `remediation/runbooks/restart-app.yaml` (versioned in repo), uploaded by Terraform.
- **Inputs**: `InstanceIds` (StringList), `AutomationAssumeRole` (String), `HealthTimeoutSeconds` (String, default `120`).
- Contract detail: [contracts/runbook-restart-app.md](contracts/runbook-restart-app.md).

## Notification (Slack message)

Ephemeral (not stored); one per incident outcome, carrying `incident_id` for correlation. Formats: [contracts/slack-notifications.md](contracts/slack-notifications.md).
