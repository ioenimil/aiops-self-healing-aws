# Implementation Plan: Hypothesis-Driven Chaos Experiment Suite

**Branch**: `002-chaos-experiment-suite` | **Date**: 2026-07-07 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/002-chaos-experiment-suite/spec.md`

## Summary

Add a code-only chaos experiment suite on top of the feature-001 platform, at
two layers. **Application layer**: a Bash runner (`chaos/run-app-experiment.sh`)
that starts the k6 load generator, injects one fault (error spike / latency /
CPU burn) against the existing `/chaos/*` endpoints, holds it for a configurable
duration, and guarantees a reset on exit via a `trap`. **Infrastructure layer**:
a new Terraform module `infra/modules/chaos/` defining two AWS FIS experiment
templates — (1) terminate one tag-matched ASG instance (`aws:ec2:terminate-
instances`, `COUNT(1)`) to prove Tier 0 healing by ASG+ALB, and (2) CPU stress
via `aws:ssm:send-command` with `AWSFIS-Run-CPU-Stress` — each guarded by a
shared CloudWatch metric-math **stop-condition alarm** (5xx rate > 30% hard
ceiling) and run under a dedicated **least-privilege FIS role** scoped to the
project tag. FIS experiments are triggered from code via
`chaos/run-fis-experiment.sh` (resolve template id from Terraform output →
`aws fis start-experiment` → poll to terminal). A `chaos/experiments.md`
hypothesis table documents every experiment (fault, blast radius, abort
condition, expected healing tier), with observed-result cells filled after runs.
The app instance role gains `AmazonSSMManagedInstanceCore` (dependency for the
SSM CPU-stress action).

## Technical Context

**Language/Version**: Bash (runner + FIS trigger scripts); Terraform ≥ 1.9 with pinned AWS provider `~> 5.x`; targets Python 3.12 FastAPI app from feature 001 (unchanged)

**Primary Dependencies**: AWS Fault Injection Service (FIS); CloudWatch alarms (metric math); AWS Systems Manager RunCommand + AWS-managed document `AWSFIS-Run-CPU-Stress`; k6 (`loadgen/steady-traffic.js`, reused); `curl`, `aws` CLI on the operator machine

**Storage**: None (application chaos state stays in-memory per instance; no new persistent stores)

**Testing**: `terraform fmt -check` / `validate` / `plan` as IaC gates; `bash -n` + `shellcheck` on the runner scripts; end-to-end validation via quickstart.md (acceptance scenarios SC-001…SC-006)

**Target Platform**: AWS eu-west-1 (single region); operator machine (Linux/macOS) for the runner and FIS trigger scripts

**Project Type**: Infrastructure-as-code stack + operator CLI tooling (layered on the feature-001 web service)

**Performance Goals**: N/A (chaos orchestration, not a hot path). Experiments run at the existing ~10 req/s k6 baseline; hold durations are operator-configurable (default 5 min).

**Constraints**: No hand-created AWS resources; all FIS/role/alarm resources in the single Terraform root, destroyable in one `terraform destroy`; blast radius bounded to the `Project` tag; stop condition uses rate-based metric math + M-of-N + explicit missing-data (Principle V); every `Resource: "*"` carries a justifying comment (Principle IV); faults never touch `/health` or `/chaos/*` (Principle III, FR-015)

**Scale/Scope**: ASG desired 1 / max 2 (feature 001); two FIS templates; one stop-condition alarm; one FIS role; three application fault types

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | Notes |
|-----------|--------|-------|
| I. Everything as Code | PASS | FIS templates, FIS role, and stop-condition alarm are Terraform in `infra/modules/chaos/`, wired into the single root. Runner + FIS trigger scripts and `chaos/experiments.md` are versioned in the repo. Experiments are triggered by a scripted `aws fis start-experiment`, not console. |
| II. Guarded Remediation | N/A (PASS) | This feature performs no automated remediation (no kill switch / cooldown / audit / Slack path). It *exercises* the platform's self-healing; the FIS stop-condition alarm is the chaos guardrail, analogous in spirit but not a remediation action. |
| III. Hypothesis-Driven Chaos | PASS (this is the feature) | Every experiment is code-defined with a stated hypothesis, injected fault, bounded blast radius (single tag-matched instance / process-local app faults), and an explicit abort condition (CloudWatch stop-condition alarm). All documented in `chaos/experiments.md`. No random/unbounded injection. |
| IV. Least-Privilege Security | PASS | Dedicated `${project}-fis` role scoped to the `Project` tag: `ec2:TerminateInstances`, `ssm:SendCommand` (document + tag-conditioned), status reads, `cloudwatch:DescribeAlarms`. Every `Resource:"*"` (e.g. `ec2:DescribeInstances`) carries a justifying comment. `AmazonSSMManagedInstanceCore` added to the app role is justified in Complexity Tracking. |
| V. Observability & Signal Quality | PASS | Stop-condition alarm is rate-based metric math `100*(ELB_5XX+Target_5XX)/RequestCount`, M-of-N datapoints, `treat_missing_data=notBreaching` — never raw counts. Reuses the same rate definition as the Grafana error-rate panel. |
| Tech stack constraints | PASS | AWS-only, eu-west-1, Terraform, existing FastAPI app on EC2/ASG/ALB; no new stack elements beyond native FIS/SSM/CloudWatch. |
| Cost constraints | PASS | FIS/alarm/role incur negligible cost; all project-tagged and removed by one `terraform destroy`. No new always-on compute. |

**Post-Phase-1 re-check**: PASS — design artifacts (data-model, contracts, quickstart) introduce no new violations. The one flagged item (`AmazonSSMManagedInstanceCore` on the app role) is recorded in Complexity Tracking with justification.

## Project Structure

### Documentation (this feature)

```text
specs/002-chaos-experiment-suite/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output
│   ├── chaos-runner-cli.md    # run-app-experiment.sh + run-fis-experiment.sh CLI contract
│   └── fis-experiments.md     # FIS template + stop-condition alarm + FIS role contract
└── tasks.md             # Phase 2 output (/speckit-tasks — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
chaos/
├── experiments.md            # Hypothesis table (experiment|tool|hypothesis|tier|observed) + fault/blast-radius/abort per experiment
├── run-app-experiment.sh     # App-level runner: validate → start k6 → inject fault → hold → trap-guaranteed reset
└── run-fis-experiment.sh     # Resolve FIS template id from tf output → aws fis start-experiment → poll to terminal

infra/
├── main.tf                   # + module "chaos" wiring (alb/tg suffixes, app instance-role name)
├── outputs.tf                # + fis_instance_termination_template_id, fis_cpu_stress_template_id, stop_condition_alarm_name
└── modules/
    ├── app/
    │   └── main.tf           # MODIFIED: attach AmazonSSMManagedInstanceCore to the app instance role (SSM RunCommand target)
    └── chaos/                # NEW custom module
        ├── main.tf           # 2× aws_fis_experiment_template, aws_cloudwatch_metric_alarm (5xx-rate stop condition), aws_iam_role + inline policy (fis.amazonaws.com)
        ├── variables.tf      # project, alb_arn_suffix, target_group_arn_suffix, app_instance_role_name, stop_5xx_ceiling_pct (default 30), cpu_stress_duration/workers, region
        └── outputs.tf        # template ids, alarm name, fis_role_arn

loadgen/
└── steady-traffic.js         # REUSED unchanged (k6 constant-arrival-rate baseline)
```

**Structure Decision**: A new top-level `chaos/` directory groups all
operator-facing chaos artifacts (the hypothesis doc `experiments.md` the
constitution names, plus the two runner scripts), keeping experiment tooling
cohesive and separate from the thin `scripts/chaos.sh` curl wrapper. All AWS
resources land in one new custom Terraform module `infra/modules/chaos/` wired
into the existing single root — consistent with the feature-001 layout (custom
modules for project-specific concerns; single `apply`/`destroy`). The only
change to existing code is a one-line IAM attachment in the app module required
to make instances reachable by the SSM CPU-stress action.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| Attaching AWS-managed `AmazonSSMManagedInstanceCore` (contains read-mostly SSM channel `Resource:"*"` actions) to the app instance role | AWS FIS `aws:ssm:send-command` (CPU-stress, FR-008) can only reach instances registered as SSM managed instances; the managed core policy is AWS's documented, reliable way to register them | A hand-written minimal SSM policy was considered but rejected as primary: it must still grant the same channel actions (`ssm:UpdateInstanceInformation`, `ssmmessages:*`, `ec2messages:*`) which themselves require `Resource:"*"`, so it yields no real scope reduction while risking RunCommand registration failures. The attachment is tag-bounded in effect (only project instances carry the role) and will carry a justifying comment. |
