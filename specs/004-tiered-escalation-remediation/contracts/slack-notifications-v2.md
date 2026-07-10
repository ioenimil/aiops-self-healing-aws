# Contract: Slack notifications v2 (rung narrative + human page)

Extends 003's `slack-notifications.md`. Same webhook, same channel; urgency is conveyed by formatting. Every message carries `incident_id` and, for ladder messages, the rung label `attempt N/M` — together these make the channel read as one incident narrative (FR-009). Webhooks cannot thread (no `thread_ts` readback), so correlation is textual.

## Message types

| Type | Color | Trigger | Key fields |
|------|-------|---------|-----------|
| `rung_resolved` | good (green) | rung verified recovered | incident_id, failure class, `attempt N/M: <action>`, MTTR, runbook execution id |
| `rung_failed` | warning (orange) | rung not verified, ladder advancing | as above + failed stage + "escalating to: <next action>" |
| `rung_blocked` | warning | guardrail blocked a rung (at-max, kill switch mid-ladder) | reason + next step |
| `paged` | danger (red) | ladder exhausted | see below |
| `disabled` / `loop_escalated` | as 003 | unchanged | unchanged |
| `scaled_in` | good | scale-in verified | desired 2→1, recovery window met |
| `scale_in_failed` | warning | scale-in runbook/verify failed | never a page |

## `paged` payload (high-urgency human page)

MUST begin with `<!channel>` in the top-level `text` (mention must be outside attachments to trigger notification), red attachment containing the **full incident context** (FR-007):

- `incident_id`, failure class, triggering alarm + detected_at
- Table of every attempt: action, started/finished, runbook execution id + status, verification result
- Current state: ASG desired/in-service count, target health summary
- Explicit call to action: automation has stopped for this target until cooldown expiry (`<t>` timestamp); kill switch command snippet for longer suppression

## Delivery rules (unchanged, restated)

- Audit write always precedes the Slack post; a failed post flips `notified=false` only.
- A failed `paged` post must still leave `status=escalated`, `outcome=escalated_paged` in the audit record.
