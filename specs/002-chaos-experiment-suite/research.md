# Phase 0 Research: Hypothesis-Driven Chaos Experiment Suite

Feature: `002-chaos-experiment-suite` | Date: 2026-07-07

All decisions resolve the Technical Context and satisfy the constitution
(Principle III hypothesis-driven chaos, Principle IV least-privilege,
Principle V rate-based alarms). No open `NEEDS CLARIFICATION` remain.

---

## R1 — Application-level chaos runner: language & shape

- **Decision**: A single Bash script `chaos/run-app-experiment.sh` that (1)
  validates args, (2) checks the app is reachable, (3) starts the k6 load
  generator in the background, (4) POSTs the chosen fault to the app's
  `/chaos/*` endpoint, (5) sleeps for the hold duration, (6) resets — with a
  `trap … EXIT` that guarantees `/chaos/reset` and k6 teardown run on any exit
  path (Ctrl-C, error, normal).
- **Rationale**: Matches the existing repo convention (`scripts/chaos.sh`,
  `loadgen/steady-traffic.js` invoked via `k6 run`). No new toolchain. The
  guaranteed-reset requirement (FR-004) maps cleanly to a Bash `trap`. Chaos
  runner logic is operator tooling, not remediation decision logic, so the
  constitution's "unit tests with mocked AWS clients" gate (for Lambda) does
  not apply; validation is exercised via the quickstart.
- **Alternatives considered**: Python runner (more testable, but adds a
  dependency and duplicates the curl/k6 orchestration already done in Bash);
  extending `scripts/chaos.sh` (rejected — that script is a thin curl wrapper;
  the experiment runner adds load orchestration + hold + guaranteed reset and
  deserves its own file grouped under `chaos/`).

## R2 — Reusing the existing chaos endpoints

- **Decision**: The runner drives the feature-001 endpoints unchanged:
  `POST /chaos/errors?rate=`, `/chaos/latency?ms=`, `/chaos/cpu?seconds=`,
  `/chaos/reset`. Fault→endpoint map: `error-spike → errors`,
  `latency → latency`, `cpu → cpu`.
- **Rationale**: FR-002/FR-015 — faults already apply to `/` only and never to
  `/health` or `/chaos/*`. This feature adds orchestration, not app changes.
- **Note (blast radius)**: With ASG desired=1 a single POST hits the one
  instance. If desired>1, the runner loops the fault POST (reusing the `LOOP`
  idea from `scripts/chaos.sh`) so the fault lands on all instances behind the
  ALB. Error/latency faults are process-local and cleared by `/chaos/reset` or
  instance replacement; CPU burn is time-boxed by the endpoint itself.

## R3 — Load generator invocation & lifecycle

- **Decision**: The runner launches `k6 run -e APP_URL=$APP_URL
  loadgen/steady-traffic.js` as a background child, captures its PID, and kills
  it in the exit trap. k6 must be on the operator's PATH (fail fast if absent).
- **Rationale**: `steady-traffic.js` is a constant-arrival-rate generator that
  holds ~10 req/s regardless of latency (so latency faults don't collapse the
  traffic signal) — exactly the steady baseline an experiment needs. Reuses
  feature 001 (Assumption in spec).
- **Alternatives considered**: A short-duration k6 scenario per experiment
  (rejected — the existing 24h steady scenario + trap-kill is simpler and keeps
  one canonical load profile).

## R4 — AWS FIS instance-termination experiment

- **Decision**: FIS experiment template with action
  `aws:ec2:terminate-instances`, targeting EC2 instances by resource tag
  `Project = var.project`, selection mode `COUNT(1)` (exactly one random
  matching instance). Defined in a new Terraform module `infra/modules/chaos/`.
- **Rationale**: FR-006/FR-007/FR-009 — terminate exactly one tag-matched
  instance to exercise Tier 0 healing (ASG `health_check_type = "ELB"` already
  set in the app module launches a replacement and the ALB routes around the
  dead target). Tag targeting bounds blast radius to this stack.
- **Alternatives considered**: `PERCENT(100)` (rejected — would kill the whole
  fleet, exceeding the stated blast radius and defeating "no sustained 5xx");
  targeting by ASG name via `aws:ec2:*` autoscaling actions (rejected — tag
  targeting is the constitution-preferred scoping boundary and is simpler).

## R5 — AWS FIS CPU-stress experiment

- **Decision**: FIS experiment template with action `aws:ssm:send-command`
  using the AWS-managed SSM document `AWSFIS-Run-CPU-Stress` (installs and runs
  `stress-ng`), targeting instances by tag `Project = var.project`,
  `documentParameters` supplying `DurationSeconds` and `CPU` (worker count),
  with a bounded `duration`.
- **Rationale**: FR-008 — drive saturation via the managed SSM action, no
  manual SSH/console. `AWSFIS-Run-CPU-Stress` is the AWS-provided document for
  exactly this and handles stress-ng install/cleanup.
- **Dependency (must be satisfied by this feature)**: FIS SSM actions require
  the target instances to be **SSM managed instances**. The app instance role
  today has only logs + a scoped `ssm:GetParameter` + `cloudwatch:PutMetricData`
  (see `infra/modules/app/main.tf`). This feature MUST attach
  `AmazonSSMManagedInstanceCore` to the app instance role so RunCommand can
  reach the instances. AL2023 ships the SSM agent preinstalled, so no user-data
  change is needed.
- **Alternatives considered**: A custom minimal SSM policy instead of the
  managed one (rejected for now — the AWS-managed core policy is the documented,
  reliable path for RunCommand registration; its wildcards are read-mostly SSM
  channel actions and will carry a justifying comment per Principle IV).
  Running stress-ng via a bespoke SSM document we author (rejected — reinvents
  `AWSFIS-Run-CPU-Stress`).

## R6 — CloudWatch-alarm stop condition (5xx hard ceiling)

- **Decision**: A dedicated CloudWatch **metric-math alarm** created in the
  `chaos` module: `5xx_rate = 100 * (HTTPCode_ELB_5XX_Count +
  HTTPCode_Target_5XX_Count) / RequestCount` on the app ALB/target-group
  dimensions, threshold = `var.stop_5xx_ceiling_pct` (default **30%**),
  evaluation `M-of-N` (e.g. 2 of 3 × 1-min datapoints), `treat_missing_data =
  notBreaching`. Both FIS templates reference this alarm ARN as a
  `stop_condition`.
- **Rationale**: FR-010 + Principle V (rate-based metric math, M-of-N,
  explicit missing-data treatment — not raw counts). 30% sits well above the
  5% demo threshold (so normal experiments run to completion) yet low enough to
  abort before a sustained outage. One shared alarm serves both templates.
- **Alternatives considered**: Raw 5xx count threshold (rejected — violates
  Principle V "rates via metric math, never raw counts"); per-template distinct
  alarms (rejected — same signal, one alarm is simpler and consistent).
- **Note**: The Grafana error-rate panel already computes the same rate metric
  math (feature 001), so the dashboard and the stop condition agree on the
  definition of "5xx rate".

## R7 — Least-privilege FIS IAM role

- **Decision**: A dedicated role `\${project}-fis` assumable by
  `fis.amazonaws.com`, with a tightly scoped inline policy:
  `ec2:TerminateInstances` and `ec2:DescribeInstances` (Describe requires `*`);
  `ssm:SendCommand` scoped to the `AWSFIS-Run-CPU-Stress` document ARN and to
  instances by the `Project` tag condition; `ssm:GetCommandInvocation` /
  `ssm:ListCommands` for status; `cloudwatch:DescribeAlarms` for the stop
  condition; and FIS experiment-logging permissions if logging to CloudWatch
  Logs is enabled. Every `Resource: "*"` carries a justifying comment.
- **Rationale**: FR-011 + Principle IV. Prefer AWS-managed FIS service policies
  as a reference but hand-write a minimal inline policy so the blast radius is
  the project tag only.
- **Alternatives considered**: Attaching the broad AWS-managed
  `AWSFaultInjectionSimulatorEC2Access` / `...SSMAccess` policies (rejected as
  the primary — they are broader than needed; may be referenced in comments but
  the delivered role is scoped by tag).

## R8 — `chaos/experiments.md` hypothesis table

- **Decision**: A Markdown doc at repo-root `chaos/experiments.md` with a table:
  `Experiment | Tool | Hypothesis | Expected Healing Tier | Observed Result`,
  one row per experiment (error-spike, latency, cpu-burn, FIS
  instance-termination, FIS cpu-stress). Each row also has, above/below the
  table, the injected fault, blast radius, and abort condition (Principle III).
  Observed-result cells start as `— (pending run)` and are filled after
  acceptance runs (FR-013).
- **Rationale**: Constitution III mandates experiments documented in
  `experiments.md` with hypothesis, fault, blast radius, abort condition.
- **Healing-tier taxonomy** (used in the table and spec): **Tier 0** =
  platform self-healing by ASG + ALB alone (no app restart, no higher
  remediation); higher tiers (app restart, Lambda-driven remediation) are
  introduced by later features and are out of scope here.

## R9 — Triggering FIS from code (no console)

- **Decision**: A helper `chaos/run-fis-experiment.sh` that resolves the FIS
  experiment-template id from Terraform output and runs `aws fis
  start-experiment`, then polls `aws fis get-experiment` until the state is
  terminal, printing status. Template ids are exposed as `infra` outputs.
- **Rationale**: FR-012/SC-003 — every experiment startable from code. The
  templates are declared in Terraform; starting an experiment is an API call,
  so a thin CLI wrapper keeps it code-driven and scriptable.
- **Alternatives considered**: A Terraform `null_resource`/`aws_fis_experiment`
  to auto-start on apply (rejected — experiments should be triggered
  deliberately by the operator, not on every `terraform apply`).

## R10 — Module wiring & outputs

- **Decision**: New module `infra/modules/chaos/` wired into `infra/main.tf`,
  receiving `project`, `alb_arn_suffix`, `target_group_arn_suffix` (for the
  stop-condition alarm dimensions, already output by the app module) and the
  app instance-role name (to attach `AmazonSSMManagedInstanceCore`). Root
  outputs add the two FIS template ids and the stop-condition alarm name.
- **Rationale**: Single Terraform root, one `apply`/`destroy` (Principle I,
  cost constraint). Reuses existing app-module outputs; no new data sources for
  the ALB dimensions.
