# Contract: Lambda ladder decision flow

Extends 003's `lambda-decision-flow.md`. Guard order remains constitutional and MUST NOT change. The Lambda now accepts three event shapes and executes **exactly one rung per invocation**.

## Event shapes

1. **Alarm event** (unchanged EventBridge alarm state-change): starts a new incident at `ladder_position = 0` for the class from `ALARM_CLASS_MAP[alarmName]`. Unknown alarm name ⇒ log + `outcome: ignored` (defense in depth).
2. **Continuation event** (async self-invoke):
   ```json
   {
     "source": "selfheal.continuation",
     "alarm_target": "<PK>",
     "detected_at": "<SK>",
     "ladder_position": 1
   }
   ```
3. **Scale-in check event** (EventBridge schedule, rate 5 min): `{"source": "selfheal.scale-in-check"}`.

## Per-rung flow (alarm and continuation events)

1. **Guard 1 — kill switch** (re-checked EVERY rung): not `"true"` / unreadable ⇒ record attempt `blocked`, close incident (`disabled` on rung 0 as in 003; on later rungs `status = escalated`, high-urgency page NOT sent — a disabled system never acts, Slack notified of suppression).
2. **Guard 2 — cooldown / idempotency**: applies to **new alarm events only** (continuations are the same incident). Unchanged 003 behavior: within cooldown or claim conflict ⇒ `loop_escalated`. Continuations instead perform a conditional update (`status = open AND ladder_position = expected`); condition failure ⇒ log + exit without acting (duplicate delivery guard).
3. **Rung action selection**: `LADDERS[failure_class][ladder_position]`.
   - `restart_runbook`: as 003 (instances resolved, runbook started, polled).
   - `scale_out_runbook`: if current desired capacity ≥ 2 ⇒ attempt `blocked` (at-max), skip to advance. Else run `set-asg-capacity(DesiredCapacity=2)`, poll to terminal status.
   - `page_human`: no runbook; send page (see below), terminal.
4. **Guard 4 — verify recovery**: poll ALB target health until all healthy (scale-out additionally requires in-service count = 2) within `verify_timeout`. Missing/ambiguous data ⇒ not verified.
5. **Guard 5 — audit then notify** (audit first; Slack failure only flips `notified`): append the attempt map, update top-level fields, post the rung-labelled Slack message ("attempt N/M: <action> — <result>").
6. **Advance**: not verified ∧ next rung exists ⇒ `ladder_position += 1`, async self-invoke with continuation event, leave `status = open`. Not verified ∧ next rung is `page_human` (or self-invoke fails) ⇒ execute the page inline: send high-urgency payload, `status = escalated`, `outcome = escalated_paged`. If the page POST itself fails: `notified = false` recorded in the audit item — escalation state is never lost (spec edge case).

## Scale-in check flow

Preconditions (all required before guards even run): desired capacity = 2; both alarms `OK`; all targets healthy; no incident item for any monitored PK created/updated in the last `SCALE_IN_RECOVERY_SECONDS` (900). Any failure ⇒ silent no-op (no audit spam every 5 min).
Then the full guard sequence with PK `scale-in#<asg>`: kill switch → cooldown (15 min, own PK) → claim → `set-asg-capacity(DesiredCapacity=1)` → verify (targets healthy, in-service = 1) → audit (`outcome = scaled_in` | `failed`) → notify. Scale-in failure notifies but never pages.

## Invariants

- Max instances never exceeds 2: Lambda never requests > 2 and ASG `max_size = 2` is the hard backstop (FR-012).
- Every invocation records a terminal or open-with-progress state; no silent exits except the scale-in no-op and duplicate-continuation guard (both logged).
- `escalated` incidents are never continued; re-arm is cooldown expiry only.
- Decision code performs no mutating AWS call except `StartAutomationExecution` and its own async re-invoke.
