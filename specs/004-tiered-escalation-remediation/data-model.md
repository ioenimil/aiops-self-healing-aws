# Data Model: Tiered Escalation & CPU-Saturation Remediation

**Feature**: 004-tiered-escalation-remediation | **Date**: 2026-07-07

Extends the 003 incident record (`specs/003-error-spike-remediation/data-model.md`) in place — same table, same keys, backwards-compatible attributes.

## Incident record (DynamoDB table `<project>-selfheal-incidents`)

One item per incident, updated in place as the ladder advances (research R6).

| Attribute | Type | Notes |
|-----------|------|-------|
| `alarm_target` | S (**PK**) | unchanged: `<alarm_name>#<target_group_arn_suffix>`; scale-in incidents use `scale-in#<asg_name>` |
| `detected_at` | S (**SK**) | unchanged |
| `incident_id` | S | unchanged — correlates all Slack messages for the incident (FR-009) |
| `alarm_name` | S | unchanged; `"scheduled"` for scale-in incidents |
| `failure_class` | S | **NEW**: `error_rate` \| `saturation` \| `scale_in` |
| `status` | S | **NEW**: `open` \| `resolved` \| `escalated` — `open` while the ladder is advancing; terminal states close automation for this incident (FR-015) |
| `ladder_position` | N | **NEW**: index of the rung currently executing / last executed (0-based); bounds continuation chains |
| `attempts` | L\<M\> | **NEW**: one map per executed rung — see below (FR-008) |
| `action` | S | final/most-recent action; new values: `scale_out_runbook`, `scale_in_runbook`, `page_human` (003 values retained) |
| `outcome` | S | terminal outcome; new values: `escalated_paged` (ladder exhausted → human page), `scaled_in` (003 values retained) |
| `runbook_execution_id`, `instance_ids`, `remediated_at`, `verified`, `verified_at`, `notified`, `ttl` | — | unchanged 003 semantics, reflecting the final rung |

### `attempts[]` entry

| Field | Type | Notes |
|-------|------|-------|
| `action` | S | `restart_runbook` \| `scale_out_runbook` \| `page_human` |
| `started_at` / `finished_at` | S | ISO-8601 UTC |
| `runbook_execution_id` | S? | absent for `page_human` |
| `runbook_status` | S? | SSM terminal status |
| `verified` | BOOL | recovery verification result for this rung |
| `outcome` | S | `recovered` \| `not_recovered` \| `blocked` (guardrail: cooldown, at-max-capacity, kill switch flipped mid-ladder) |

### Validation rules

- Conditional-put claim on first rung only (unchanged concurrency guard); continuation invocations perform conditional **updates** guarded on `status = open AND ladder_position = <expected>` so a duplicated continuation event cannot double-execute a rung.
- `status` must reach a terminal value on every path; `escalated` items are untouchable by automation until cooldown expiry (fresh alarm ⇒ new item, per clarification).
- Kill switch is re-checked at the start of every rung (edge case: flipped mid-ladder ⇒ attempt outcome `blocked`, incident `status = escalated` iff page already required, else `resolved`-with-`disabled`-style close per contract).
- Scale-out at max capacity (desired already 2) ⇒ attempt outcome `blocked`, advance ladder (spec edge case).
- Ambiguous verification (missing metrics/health data) ⇒ `verified = false`, advance ladder — never close on ambiguity.

### State transitions

```text
alarm event ──guards fail (kill switch / cooldown / claim)──► terminal (003 semantics, status=escalated for loop_escalated)
alarm event ──guards pass──► status=open, ladder_position=0, rung 1 executes
  rung verified ───────────► status=resolved, outcome=auto_resolved
  rung not verified & next rung exists ──► append attempt, ladder_position+1, async self-invoke (continuation)
  rung not verified & next rung = page ──► send page, append attempt, status=escalated, outcome=escalated_paged
scale-in check (every 5 min) ── desired=2 ∧ alarms OK ∧ targets healthy ∧ no incident touched <15 min ∧ guards pass
                              ──► scale_in incident: runbook(1) → verify → status=resolved, outcome=scaled_in
```

## Ladders (Lambda configuration, rendered by Terraform into env)

| Failure class | Rungs |
|---|---|
| `error_rate` | `restart_runbook` → `scale_out_runbook` → `page_human` |
| `saturation` | `scale_out_runbook` → `page_human` |
| `scale_in` | `scale_in_runbook` (single rung; failure notifies, never pages) |

Alarm→class map (env `ALARM_CLASS_MAP`): `{"<project>-target-5xx-rate": "error_rate", "<project>-asg-cpu-high": "saturation"}`.

## Kill switch, restart runbook, table billing

Unchanged from 003.

## New runbook: `set-asg-capacity`

- **Source of truth**: `remediation/runbooks/set-asg-capacity.yaml`, uploaded by Terraform.
- **Inputs**: `AsgName` (String), `DesiredCapacity` (String: "1" | "2"), `AutomationAssumeRole` (String).
- Contract: [contracts/runbook-set-asg-capacity.md](contracts/runbook-set-asg-capacity.md).

## Notifications

Ephemeral; one message per rung outcome plus the page. Formats: [contracts/slack-notifications-v2.md](contracts/slack-notifications-v2.md).
