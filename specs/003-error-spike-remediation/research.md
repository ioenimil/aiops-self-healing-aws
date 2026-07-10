# Research: Automated Detection and Guarded Remediation of Error Spikes

**Feature**: 003-error-spike-remediation | **Date**: 2026-07-07

No NEEDS CLARIFICATION markers remained in the Technical Context; research resolved design choices below.

## R1 — Alarm definition: reuse metric-math rate pattern

- **Decision**: New alarm `<project>-target-5xx-rate` in the remediation module using metric math: `(HTTPCode_Target_5XX_Count / RequestCount) * 100 > 5`, period 60 s, `evaluation_periods = 5`, `datapoints_to_alarm = 3`, `treat_missing_data = "notBreaching"`. Dimensions from the existing `module.app` outputs (`alb_arn_suffix`, `target_group_arn_suffix`).
- **Rationale**: Matches Principle V (rate via metric math, M-of-N, explicit missing-data) and mirrors the proven pattern in `infra/modules/chaos/main.tf:154` (`stop_5xx_rate`). Target-level 5xx (not ELB-generated 5xx) is the app-error signal the restart can actually fix. `FILL(RequestCount, 0)`-style division guards handled the same way as the chaos alarm.
- **Alternatives considered**: Reusing the chaos stop-condition alarm — rejected: different purpose (abort experiments vs. trigger remediation), different thresholds/ownership, and coupling would let a remediation tune break chaos guardrails. Anomaly-detection alarm — rejected: spec mandates a fixed 5% threshold.

## R2 — Trigger path: EventBridge rule on alarm state change

- **Decision**: EventBridge rule on `source = ["aws.cloudwatch"]`, `detail-type = ["CloudWatch Alarm State Change"]`, filtered to this alarm's name and `detail.state.value = ["ALARM"]`, targeting the Lambda directly (with `aws_lambda_permission`).
- **Rationale**: Spec-mandated. Filtering to ALARM-only in the rule (not in code) prevents OK-transition invocations entirely. No SNS hop needed — one target, no fan-out requirement.
- **Alternatives considered**: Alarm → SNS → Lambda — rejected: extra resource with no benefit at this scale. Alarm actions with `lambda:` target ARN — rejected: direct alarm→Lambda actions bypass EventBridge, contradicting the spec's stated architecture.

## R3 — Kill switch semantics

- **Decision**: SSM Parameter `/selfheal/enabled` (type String, values `"true"`/`"false"`, Terraform-created with default `"true"`, `lifecycle { ignore_changes = [value] }` so operators can flip it without Terraform drift-fighting). Lambda treats anything other than exactly `"true"` — including a missing parameter or a read error — as disabled (fail-safe), notifies Slack, records the decision, and stops.
- **Rationale**: Principle II guard 1; the spec's edge case requires fail-safe on unreadable parameter. `ignore_changes` keeps Principle I intact (the parameter itself is IaC) while allowing its *value* to be an operational control.
- **Alternatives considered**: DynamoDB flag — rejected: SSM Parameter is the constitutionally named mechanism. Lambda environment variable — rejected: changing it requires a deploy, defeating the purpose of a kill switch.

## R4 — Idempotency/cooldown: DynamoDB conditional write, single table

- **Decision**: One table `<project>-selfheal-incidents`, PK `alarm_target` (alarm name + `#` + target scope), SK `detected_at` (ISO-8601). Cooldown check = `Query` latest item for the PK; if its `detected_at` is within 15 min and its action was a remediation (not a skipped/disabled record), escalate as "remediation loop suspected". The incident item doubles as the cooldown marker — no second table. Concurrency: the incident item is written with `attribute_not_exists` conditional put keyed on (PK, SK) before the runbook starts, so two near-simultaneous invocations cannot both proceed.
- **Rationale**: Audit trail and cooldown state are the same data (spec FR-005/FR-009); one on-demand table stays free-tier-adjacent and satisfies "escalate instead of repeat". TTL attribute (e.g., 90 days) keeps the lab table tidy without deleting demo-relevant history.
- **Alternatives considered**: Separate lock table with TTL-based lease — rejected: more moving parts for the same guarantee at this scale. GSI for time queries — rejected: PK+SK query already answers "latest remediation for this alarm/target".

## R5 — Runbook: SSM Automation document (schemaVersion 0.3) in repo

- **Decision**: `remediation/runbooks/restart-app.yaml`, uploaded via `aws_ssm_document` (`document_type = "Automation"`, `document_format = "YAML"`, content from `file()`). Steps: (1) `aws:runCommand` with `AWS-RunShellScript` on the affected instance IDs — `systemctl restart demo-app.service`; (2) `aws:runCommand` verification step polling `curl -fsS http://localhost:8000/health` with retries until healthy or timeout. Instance IDs are a document input parameter supplied by the Lambda (resolved from the ASG, `module.app.asg_name`). Document runs under a dedicated Automation assume-role.
- **Rationale**: Principle I (runbook as versioned YAML in repo) and Principle II (Lambda decides, SSM executes). The app instances already have the SSM agent + instance role from feature 002's FIS RunCommand work. The in-document verification satisfies the spec's "includes a verification step polling /health"; the Lambda's own ALB-level verification (R6) is the second, independent check.
- **Alternatives considered**: Lambda calling `ssm:SendCommand` directly — rejected: not a versioned Automation document; loses the auditable runbook artifact. ASG instance-refresh as remediation — rejected: spec says restart the service, and instance replacement is explicitly out of scope.

## R6 — Recovery verification by the Lambda

- **Decision**: After the Automation execution reports success, the Lambda polls `elbv2:DescribeTargetHealth` for the target group until all registered targets are `healthy` (and optionally checks the alarm has left ALARM), up to 5 minutes (configurable `VERIFY_TIMEOUT_SECONDS` env var), sleeping ~15 s between polls. Lambda timeout set to 600 s to cover runbook wait + verification. Outcome `auto_resolved` if healthy in time; `failed` + Slack escalation otherwise.
- **Rationale**: Target health is the fastest trustworthy recovery signal (ALB health checks hit `/health`, which chaos faults never affect — so healthy targets + subsiding 5xx means the restart worked). Waiting for the alarm itself to return to OK could take 5+ extra minutes of datapoints; target health keeps the demo within the ~10-minute window while the alarm's own OK transition remains visible on the dashboard.
- **Alternatives considered**: Step Functions for the wait loop — rejected: a single ≤10-min synchronous Lambda is simpler and free; Step Functions adds a state machine for one linear flow. Waiting for alarm OK — kept as a secondary signal only, for the reason above.

## R7 — Slack notification

- **Decision**: Slack incoming webhook URL passed as a sensitive Terraform variable → Lambda environment variable. Messages built as Slack Block Kit JSON, posted with stdlib `urllib.request` (no external packages → no Lambda packaging/layer step; `archive_file` zip of plain sources suffices). One message per outcome: auto-resolved (timeline), failed (escalation), disabled, loop-suspected. Notification failures are caught and logged; the audit write happens before notification (FR-011).
- **Rationale**: Constitution names Slack incoming webhook. Keeping the Lambda dependency-free makes the Terraform build trivial and reproducible.
- **Alternatives considered**: Storing the webhook in SSM SecureString read at runtime — noted as slightly cleaner secret handling, but env var (sensitive var, not committed) is acceptable for the lab and avoids an extra decrypt permission; revisit if the repo becomes shared. SNS→Slack via AWS Chatbot — rejected: heavier setup, loses custom timeline formatting.

## R8 — Identifying "affected instances"

- **Decision**: The Lambda resolves in-service instance IDs from the ASG (`autoscaling:DescribeAutoScalingGroups` on `module.app.asg_name`) at decision time and passes them to the runbook. If zero instances resolve, escalate to Slack (spec edge case) instead of running the runbook.
- **Rationale**: With chaos faults being per-instance in-memory state and an ASG of 1–2, restarting all in-service ASG members is the correct blast radius; per-target 5xx attribution from ALB metrics is not available at instance granularity without log analysis, which is out of scope.
- **Alternatives considered**: Parsing unhealthy targets from `DescribeTargetHealth` to restart only unhealthy ones — rejected: error-spiking instances typically still pass `/health` (faults never affect `/health`), so "unhealthy" wouldn't identify them.

## R9 — Unit-test strategy

- **Decision**: pytest; `decision.py` receives its AWS clients and clock via constructor/parameter injection (`aws.py` provides real ones), so tests use `unittest.mock.Mock` — no moto/localstack dependency. Branch coverage matrix: kill switch disabled, kill switch unreadable (fail-safe), cooldown hit → loop escalation, cooldown clear → happy path (runbook + verify + auto-resolved record + Slack timeline), runbook failure, verification timeout → failed escalation, zero instances → escalation, Slack failure does not block audit write.
- **Rationale**: Constitution mandates mocked-AWS-client unit tests for exactly these branches; injection keeps tests fast and deterministic.
- **Alternatives considered**: moto — rejected: heavier dependency, and the decision logic (not AWS emulation fidelity) is what needs testing.
