# Research: Tiered Escalation & CPU-Saturation Remediation

**Feature**: 004-tiered-escalation-remediation | **Date**: 2026-07-07

All decisions extend the deployed 003 pipeline (Lambda decision brain + SSM Automation + DynamoDB + Slack); nothing is replaced.

## R1 — Saturation detection signal

**Decision**: CloudWatch alarm on `AWS/EC2 CPUUtilization`, `Average`, dimension `AutoScalingGroupName=<asg>`, threshold ≥ 80%, period 60 s, **4-of-5 datapoints**, `treat_missing_data = notBreaching`. Enable detailed monitoring on the launch template (`monitoring { enabled = true }`) so 1-minute datapoints exist.

**Rationale**: Matches the clarified "≥80% sustained ~5 minutes" while staying M-of-N flap-resistant (Principle V). ASG-dimension average is fleet-level, so a second instance joining mid-incident correctly lowers the signal. Default EC2 metrics are 5-minute; detailed monitoring is the cheapest way to get M-of-N over a 5-minute window (a handful of metrics, pennies/month).

**Alternatives considered**: CW Agent per-instance CPU (already shipped for memory) — per-instance dimension breaks when instance IDs churn on scale-out; period 300 with 1 datapoint — violates the M-of-N anti-flapping rule.

## R2 — Scale-out/scale-in execution mechanism

**Decision**: One new SSM Automation runbook, `remediation/runbooks/set-asg-capacity.yaml`, taking `AsgName` and `DesiredCapacity` inputs: `aws:executeAwsApi SetDesiredCapacity` (honoring the ASG max of 2) followed by an `aws:waitForAwsResourceProperty` step until in-service instance count equals the target. The Lambda invokes it for both scale-out (2) and scale-in (1).

**Rationale**: Principle II — Lambda is the brain, runbooks are the hands; a direct ASG API call from the Lambda would put execution in the decision path. One parameterized runbook covers both directions with no duplication and is versioned in the repo (Principle I).

**Alternatives considered**: Direct `autoscaling:SetDesiredCapacity` from the Lambda (violates brain/hands separation); ASG target-tracking scaling policy (fully bypasses the five guards — kill switch, cooldown, audit would not apply); separate scale-out/scale-in runbooks (needless duplication).

## R3 — Escalation ladder execution model

**Decision**: **One Lambda invocation per rung**, chained by asynchronous self-invocation. Each invocation runs the full guard sequence for exactly one rung (kill switch → cooldown/claim → runbook → verify → audit update → notify). If verification fails and a next rung exists, the invocation appends the attempt to the incident record and async-invokes itself with a *continuation event* (`{source: "selfheal.continuation", incident key, ladder_position}`); the final rung's failure produces the human page. Ladder position stored in the incident item bounds the chain (defense against loops).

**Rationale**: The worst-case single-invocation ladder (restart runbook 480 s + verify 300 s + scale-out runbook ~300 s + instance boot + verify 300 s) exceeds the 900 s Lambda maximum timeout. Per-rung invocations keep each run well inside the timeout, make every rung individually visible in the audit trail (FR-008) as it happens, and reuse the existing event-driven entrypoint.

**Alternatives considered**: Single invocation with tightened budgets (cannot fit scale-out instance boot time inside 900 s minus restart budget); Step Functions state machine (correct but a whole new orchestration surface for a 3-rung ladder — rejected on complexity/cost for a lab); waiting for the alarm to re-fire (alarms only notify on state *change*; a still-broken system never re-triggers).

## R4 — Failure-class routing

**Decision**: Map alarm name → failure class in the Lambda via an environment variable (JSON map rendered by Terraform: `{"<project>-target-5xx-rate": "error_rate", "<project>-asg-cpu-high": "saturation"}`). Ladders per class: `error_rate: [restart, scale_out, page]`, `saturation: [scale_out, page]`.

**Rationale**: Terraform owns both alarm names and the Lambda env, so the mapping can never drift; no new lookup infrastructure. The saturation ladder has no restart rung (restarting a CPU-saturated service on the same instance does not address saturation — spec assumption).

**Alternatives considered**: Alarm tags read at runtime (extra API call + IAM); separate Lambda per class (duplicated guards, doubled test surface).

## R5 — Scale-in trigger

**Decision**: An EventBridge **scheduled rule (rate: 5 minutes)** invokes the same Lambda with a `selfheal.scale-in-check` event. The check is a no-op unless: desired capacity is 2, **and** no incident item for any monitored target is open/updated within the last 15 minutes (clarified sustained-recovery window), **and** both alarms are in `OK`, **and** all targets are healthy. When it acts, it runs the same guard sequence (kill switch, its own cooldown, `set-asg-capacity` runbook with 1, verify, audit, notify) and records a `scale_in` incident item.

**Rationale**: The clarified answer requires automated, guarded scale-in. A schedule + explicit checks keeps the decision in the Lambda (auditable, kill-switch-guarded), unlike an ASG scheduled action or low-CPU alarm which would act outside the guards. 5-minute cadence bounds the over-capacity overrun to ≤ 20 minutes total.

**Alternatives considered**: low-CPU CloudWatch alarm → Lambda (an *alarm* for a healthy state inverts alarm semantics and flaps at idle); ASG scheduled action / target tracking (bypasses guards); manual runbook (rejected in clarify).

## R6 — Incident record evolution (multi-step ladders)

**Decision**: Keep the single-table, single-item-per-incident design. Add: `failure_class`, `status` (`open` | `resolved` | `escalated`), `ladder_position` (N), and `attempts` — a list of maps, one per rung (`action`, `started_at`, `runbook_execution_id?`, `runbook_status?`, `verified`, `outcome`). Top-level `action`/`outcome` keep their 003 semantics (final action / terminal outcome) so existing readers and the cooldown query are unchanged. Continuation invocations update the *existing* item (keyed by `alarm_target` + `detected_at` carried in the continuation event) instead of creating new ones.

**Rationale**: FR-008 requires the full ladder reconstructable from the audit store; a list attribute keeps one incident = one item (simple cooldown query, one Slack correlation id) while recording every rung. Backwards-compatible with 003 items.

**Alternatives considered**: One item per rung (breaks the `Query Limit=1` cooldown lookup and scatters one incident across items); separate attempts table (second table for a lab-scale write volume).

## R7 — Human page & Slack incident narrative

**Decision**: Extend `remediation/slack.py` with a `paged` payload: `<!channel>` mention, red attachment, and the full incident context — failure class, alarm, every attempt (action, timestamps, runbook status, verification result), current desired capacity/target health, and `incident_id`. All messages for one incident already carry `incident_id`; every ladder message states its rung ("attempt 2/3: scale-out") so the channel reads as one narrative (FR-009).

**Rationale**: Clarified/assumed: Slack-only paging, urgency by formatting + `<!channel>`; no new notification infrastructure.

**Alternatives considered**: Separate pager channel or PagerDuty/Opsgenie (out of stack, adds credentials and cost); Slack threads via `thread_ts` (incoming webhooks cannot read message timestamps back, so true threading is impossible — correlation by `incident_id` + rung labels instead).

## R8 — Cooldown semantics across classes and rungs

**Decision**: Cooldown stays keyed on the incident PK (`alarm_target`), so error-rate and saturation incidents cool down independently. Ladder continuations are exempt from the cooldown check (they are the *same* incident, identified by the continuation event); only *new* alarm events are cooldown-checked, and a new alarm during an open incident or within cooldown of a terminal one escalates (`loop_escalated`) as in 003. An `escalated` incident re-arms purely by cooldown expiry (clarified Q2). Scale-in has its own PK (`scale-in#<asg>`) and the same 15-minute cooldown.

**Rationale**: Preserves 003's proven concurrency/idempotency design; per-class independence follows naturally from per-alarm PKs.

**Alternatives considered**: Global cooldown across classes (a saturation incident would wrongly suppress an unrelated error-rate remediation); manual re-arm (rejected in clarify).

## R9 — IAM additions (least privilege)

**Decision**:
- Automation role: `autoscaling:SetDesiredCapacity` + `autoscaling:DescribeAutoScalingGroups` scoped to the ASG ARN (`Describe*` requires `Resource: "*"` — AWS does not support resource-level scoping for it; justifying comment required per Principle IV).
- Lambda role additions: `lambda:InvokeFunction` on **its own ARN only** (self-continuation), `cloudwatch:DescribeAlarms` on the two alarm ARNs (scale-in health gate), start-execution rights on the new runbook document.

**Rationale/Alternatives**: Same pattern as 003; no wildcards beyond the AWS-mandated `Describe*` exception.
