# Phase 1 Data Model: Hypothesis-Driven Chaos Experiment Suite

Feature: `002-chaos-experiment-suite` | Date: 2026-07-07

This feature has no persistent data store. The "entities" below are
configuration objects (Terraform resources, CLI parameters) and the documented
experiment records. They map the spec's Key Entities to concrete shapes.

---

## E1 — Chaos experiment (record in `chaos/experiments.md`)

One row per experiment plus prose for the guardrail fields.

| Field | Meaning | Values |
|-------|---------|--------|
| `experiment` | Short name | `error-spike`, `latency`, `cpu-burn`, `fis-instance-termination`, `fis-cpu-stress` |
| `tool` | Injection mechanism | `app /chaos/*` (first three) or `AWS FIS` (last two) |
| `hypothesis` | Predicted system behavior | e.g. "error-rate panel rises >5% then returns to ~0% after reset"; "ASG replaces the terminated instance with no sustained 5xx" |
| `expected_healing_tier` | Who is expected to absorb it | `Tier 0` (ASG+ALB) for instance-termination; `n/a — observation only` for app faults / saturation demos |
| `observed_result` | Filled after a run | starts `— (pending run)` |
| `injected_fault` | The fault applied | rate/delay/burn params, terminate-1-instance, or stress-ng workers×duration |
| `blast_radius` | Bound on impact | "process-local, `/` only" or "1 tag-matched instance" or "tag-matched fleet, time-boxed" |
| `abort_condition` | Guardrail | app faults: trap-guaranteed reset + hold timeout; FIS: stop-condition alarm (5xx > ceiling) |

**Validation**: every experiment MUST have non-empty `hypothesis`,
`injected_fault`, `blast_radius`, `abort_condition` before it is run
(Principle III, FR-014).

## E2 — Application experiment run (CLI invocation of `run-app-experiment.sh`)

| Field | Source | Rules |
|-------|--------|-------|
| `fault_type` | arg 1 | one of `error-spike` \| `latency` \| `cpu` — reject otherwise (FR-003) |
| `magnitude` | arg 2 | `error-spike`: rate `0..1`; `latency`: ms `0..30000`; `cpu`: seconds `0..300` (matches app endpoint bounds) |
| `hold_seconds` | `--hold` / arg 3 | integer > 0 (FR-003); default 300 |
| `APP_URL` | env | required; runner fails fast if unreachable (FR-005) |
| `LOOP` | env | optional; repeat fault POST N times to cover desired>1 fleet |

**State transitions (runner lifecycle)**:
`validate → preflight (app reachable, k6 present) → start-load → inject → hold →
reset → stop-load → exit`. A failure or signal at any state after `start-load`
jumps to `reset → stop-load` via the EXIT trap (FR-004). Reset on no-active-fault
is a safe no-op (edge case).

## E3 — FIS experiment template (Terraform `aws_fis_experiment_template`)

Two instances of this entity.

| Field | Instance-termination | CPU-stress |
|-------|----------------------|-----------|
| `action` | `aws:ec2:terminate-instances` | `aws:ssm:send-command` (doc `AWSFIS-Run-CPU-Stress`) |
| `target` | EC2 instances, tag `Project=<project>`, `selectionMode=COUNT(1)` | EC2 instances, tag `Project=<project>`, `selectionMode` all-matching |
| `duration` | n/a (terminate is instantaneous) | ISO-8601 duration bound (e.g. `PT5M`) |
| `doc parameters` | — | `DurationSeconds`, `CPU` (worker count) |
| `stop_condition` | → E4 alarm ARN | → E4 alarm ARN |
| `role_arn` | → E5 role | → E5 role |
| tags | project default_tags | project default_tags |

**Validation**: `selectionMode COUNT(1)` for termination (exactly one, FR-007);
target filter MUST be the `Project` tag only (FR-009); `stop_condition` and
`role_arn` MUST be set (FR-010/FR-011).

## E4 — Stop-condition alarm (Terraform `aws_cloudwatch_metric_alarm`)

Single shared alarm referenced by both templates.

| Field | Value |
|-------|-------|
| metric | metric-math `e1 = 100*(m_elb5xx + m_tgt5xx)/m_req` |
| `m_elb5xx` | `AWS/ApplicationELB HTTPCode_ELB_5XX_Count`, dim `LoadBalancer=<alb_arn_suffix>` |
| `m_tgt5xx` | `HTTPCode_Target_5XX_Count`, dims `LoadBalancer`,`TargetGroup=<tg_arn_suffix>` |
| `m_req` | `RequestCount`, dim `LoadBalancer=<alb_arn_suffix>` |
| threshold | `stop_5xx_ceiling_pct` (default 30) |
| comparison | `GreaterThanThreshold` |
| datapoints | M-of-N (e.g. 2 of 3), period 60s |
| `treat_missing_data` | `notBreaching` |

**Validation**: rate via metric math, never raw counts (Principle V); ceiling
> 5% demo threshold so normal runs complete, low enough to abort a real outage.

## E5 — FIS IAM role (Terraform `aws_iam_role` + inline policy)

| Field | Value |
|-------|-------|
| trust | `fis.amazonaws.com` |
| perms | `ec2:TerminateInstances` (tag-conditioned), `ec2:DescribeInstances` (`*` — Describe has no resource-level scope; commented), `ssm:SendCommand` (scoped to `AWSFIS-Run-CPU-Stress` doc ARN + instances by `Project` tag), `ssm:GetCommandInvocation`/`ssm:ListCommands` (status), `cloudwatch:DescribeAlarms` (stop-condition read) |

**Validation**: least privilege scoped to project tag (FR-011, Principle IV);
each `Resource:"*"` carries a justifying comment.

## E6 — App instance role change (dependency)

Attach AWS-managed `AmazonSSMManagedInstanceCore` to the existing app instance
role so instances register as SSM managed instances (precondition for E3
CPU-stress). Justified in plan Complexity Tracking. No user-data change (SSM
agent preinstalled on AL2023).
