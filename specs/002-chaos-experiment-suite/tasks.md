# Tasks: Hypothesis-Driven Chaos Experiment Suite

**Feature**: `002-chaos-experiment-suite` | **Input**: plan.md, spec.md, data-model.md, contracts/, quickstart.md

**Tests**: Not requested as a phase (this is IaC + operator tooling). Quality gates are `terraform fmt/validate/plan`, `bash -n` + `shellcheck`, and the quickstart acceptance runs (SC-001…SC-006).

## Format

`- [ ] [TaskID] [P?] [Story?] Description with file path`

- **[P]** = parallelizable (different files, no incomplete dependency)
- **[US1/US2/US3]** = user story the task serves

---

## Phase 1: Setup

- [X] T001 Create top-level `chaos/` directory with a placeholder `chaos/.gitkeep` and confirm `loadgen/steady-traffic.js` from feature 001 exists (reused unchanged)
- [X] T002 Scaffold the new module directory `infra/modules/chaos/` with empty `main.tf`, `variables.tf`, `outputs.tf`

---

## Phase 2: Foundational (blocking prerequisites)

**These provision the shared infrastructure all FIS experiments depend on. Must complete before US2/US3. US1 (app-level) does not depend on this phase.**

- [X] T003 Define all module inputs in `infra/modules/chaos/variables.tf` per contract: `project`, `region`, `alb_arn_suffix`, `target_group_arn_suffix`, `app_instance_role_name`, `stop_5xx_ceiling_pct` (default 30), `cpu_stress_duration` (default `"PT5M"`), `cpu_stress_workers` (default 0)
- [X] T004 Implement the FIS least-privilege IAM role + inline policy in `infra/modules/chaos/main.tf` (R4): trust `fis.amazonaws.com`; statements for `ec2:TerminateInstances` (tag-conditioned `aws:ResourceTag/Project`), `ec2:DescribeInstances` (`Resource:"*"` with justifying comment), `ssm:SendCommand` (scoped to `AWSFIS-Run-CPU-Stress` doc ARN + tag-conditioned instances), `ssm:GetCommandInvocation`/`ssm:ListCommands` (status, comment any `*`), `cloudwatch:DescribeAlarms` (`Resource:"*"` with justifying comment)
- [X] T005 Implement the shared stop-condition alarm `aws_cloudwatch_metric_alarm` in `infra/modules/chaos/main.tf` (R3): metric-math `e1 = 100*(elb5xx + tgt5xx)/req` over 60s Sum periods, `threshold = var.stop_5xx_ceiling_pct`, `GreaterThanThreshold`, `evaluation_periods = 3`, `datapoints_to_alarm = 2`, `treat_missing_data = "notBreaching"`
- [X] T006 Define module outputs in `infra/modules/chaos/outputs.tf`: `fis_instance_termination_template_id`, `fis_cpu_stress_template_id`, `stop_condition_alarm_name`, `fis_role_arn`
- [X] T007 Attach AWS-managed `AmazonSSMManagedInstanceCore` to the app instance role via `aws_iam_role_policy_attachment` using `var.app_instance_role_name` (R5/E6); add the plan Complexity-Tracking justification as a comment in `infra/modules/chaos/main.tf`
- [X] T008 Wire `module "chaos"` into `infra/main.tf`, passing `project`, `region`, `alb_arn_suffix`, `target_group_arn_suffix`, and the app instance-role name from `module.app`; surface the four chaos outputs in `infra/outputs.tf`
- [X] T009 Run the IaC foundational gate: `terraform -chdir=infra fmt -check`, `terraform -chdir=infra validate` (must pass with chaos module wired)

---

## Phase 3: User Story 1 — Guarded application-level fault experiment (Priority: P1) 🎯 MVP

**Goal**: An operator runs a single command that starts load, injects one app fault (error-spike / latency / cpu), holds it, and guarantees reset on exit.

**Independent Test**: Run `chaos/run-app-experiment.sh error-spike 0.5 --hold 300` against the feature-001 platform; confirm the error-rate panel rises above 5% during the hold and returns to ~0% after the automatic reset — no manual endpoint calls (SC-001).

- [X] T010 [US1] Create `chaos/run-app-experiment.sh` with arg parsing for `<fault-type> <magnitude> [--hold <seconds>]` and env `APP_URL` (required), `LOOP` (optional, default 1) per the CLI contract
- [X] T011 [US1] Implement validation in `chaos/run-app-experiment.sh` (FR-003): `fault-type` ∈ {error-spike, latency, cpu}; magnitude bounds (error-spike 0..1, latency 0..30000, cpu 0..300); `hold` integer > 0 (default 300); exit `2` on invalid usage before any load/inject
- [X] T012 [US1] Implement preflight in `chaos/run-app-experiment.sh` (FR-005): verify `k6` and `curl` on PATH and `GET $APP_URL/health` is healthy; fail fast with exit `3` and a clear message, no load started, no success reported
- [X] T013 [US1] Install the `EXIT` trap in `chaos/run-app-experiment.sh` (FR-004) that runs `POST /chaos/reset` and kills the k6 child — armed BEFORE the fault is injected so reset is guaranteed on Ctrl-C / error / normal exit; reset with no active fault is a safe no-op
- [X] T014 [US1] Implement the run sequence in `chaos/run-app-experiment.sh` (FR-001/FR-002): start `k6 run -e APP_URL=$APP_URL loadgen/steady-traffic.js` in background (record PID) → `POST` the mapped chaos endpoint (`error-spike`→`/chaos/errors`, `latency`→`/chaos/latency`, `cpu`→`/chaos/cpu`) with magnitude, looped `LOOP` times → sleep `hold` with progress → normal exit `0` (trap resets); faults never target `/health` or `/chaos/*` (FR-015)
- [X] T015 [US1] Lint/gate `chaos/run-app-experiment.sh` with `bash -n` and `shellcheck`; make executable (`chmod +x`)

**Checkpoint**: US1 is independently demoable (MVP) — error-spike, latency, and cpu experiments plus the interrupted-run reset guarantee (SC-005) all work with only the feature-001 platform.

---

## Phase 4: User Story 2 — Prove Tier 0 self-healing via FIS instance termination (Priority: P2)

**Goal**: A code-defined FIS experiment terminates one tag-matched instance; the ASG replaces it and the ALB routes around it with no sustained 5xx.

**Independent Test**: With steady load running, `chaos/run-fis-experiment.sh instance-termination` terminates exactly one tag-matched instance; the ASG returns to desired healthy count and 5xx shows at most a brief transient (SC-002) — all from code.

- [X] T016 [US2] Implement the instance-termination `aws_fis_experiment_template` in `infra/modules/chaos/main.tf` (R1): action `aws:ec2:terminate-instances`; target `aws:ec2:instance`, `resource_tag { Project = var.project }`, `selection_mode = "COUNT(1)"`; `stop_condition` → stop-alarm ARN; `role_arn` → FIS role
- [X] T017 [US2] Create `chaos/run-fis-experiment.sh` accepting `<instance-termination | cpu-stress>`: resolve template id from `terraform -chdir=infra output -raw fis_<name>_template_id`, `aws fis start-experiment`, poll `aws fis get-experiment` to terminal state printing transitions; exit codes `0` completed / `1` failed / `10` stopped-by-condition (print stop reason) / `2` bad usage or template id not found
- [X] T018 [US2] Lint/gate `chaos/run-fis-experiment.sh` with `bash -n` and `shellcheck`; make executable (`chmod +x`)
- [X] T019 [US2] Run `terraform -chdir=infra plan` and confirm the instance-termination template appears, Project-tagged, with the stop condition and FIS role attached, and no changes break the feature-001 plan

**Checkpoint**: `chaos/run-fis-experiment.sh instance-termination` runs end-to-end and demonstrates Tier 0 healing (SC-002).

---

## Phase 5: User Story 3 — Drive saturation via FIS CPU stress (Priority: P3)

**Goal**: A code-defined FIS experiment runs CPU stress on tag-matched instances via SSM RunCommand, driving the saturation signal, bounded by the same stop condition.

**Independent Test**: With load running, `chaos/run-fis-experiment.sh cpu-stress` raises the CPU % panel during the window and self-aborts if the 5xx ceiling is breached (SC-004).

- [X] T020 [US3] Implement the CPU-stress `aws_fis_experiment_template` in `infra/modules/chaos/main.tf` (R2): action `aws:ssm:send-command`, `documentArn = arn:aws:ssm:<region>::document/AWSFIS-Run-CPU-Stress`, `documentParameters = { DurationSeconds, CPU = var.cpu_stress_workers }`, action `duration = var.cpu_stress_duration`; target `aws:ec2:instance`, `resource_tag { Project = var.project }`, `selection_mode = "ALL"`; `stop_condition` → stop-alarm; `role_arn` → FIS role (depends on T007 SSM attachment)
- [X] T021 [US3] Run `terraform -chdir=infra plan` and confirm the final resource set: 2 FIS templates, 1 alarm, 1 role (+inline policy), 1 role-policy-attachment — all Project-tagged

**Checkpoint**: `chaos/run-fis-experiment.sh cpu-stress` runs end-to-end and the stop-condition abort path (SC-004) is exercisable.

---

## Phase 6: Polish & Cross-Cutting

- [X] T022 [P] Author `chaos/experiments.md` (FR-013/FR-014, SC-006): hypothesis table with columns experiment | tool | hypothesis | expected_healing_tier | observed_result for all five experiments (error-spike, latency, cpu-burn, fis-instance-termination, fis-cpu-stress), plus injected_fault / blast_radius / abort_condition per experiment; observed-result cells start `— (pending run)`
- [X] T023 Remove `chaos/.gitkeep` once real files exist in `chaos/`
- [X] T024 Execute the quickstart acceptance runs (SC-001…SC-006) from `specs/002-chaos-experiment-suite/quickstart.md` and fill the Observed Result column in `chaos/experiments.md`

---

## Dependencies & Execution Order

- **Setup (P1)** → **Foundational (P2)** blocks US2 and US3 (they need the FIS role, stop alarm, module wiring, and SSM attachment).
- **US1 (P3)** depends only on Setup (T001) + the feature-001 platform — it can start in parallel with the Foundational phase.
- **US2 (P4)** depends on Foundational (T004–T009).
- **US3 (P5)** depends on Foundational (T007 SSM attachment especially) and reuses `run-fis-experiment.sh` from US2 (T017).
- **Polish (P6)**: T022 can be written any time; T024 requires all prior phases + a deployed platform.

## Parallel Opportunities

- Within Foundational: T003, T004, T005, T006 touch shared `main.tf`/`variables.tf`/`outputs.tf` — sequence T003→(T004,T005,T006) carefully; T003 (variables) and T006 (outputs) are separate files and can run in parallel.
- **US1 (T010–T015) can proceed fully in parallel with the Foundational + US2/US3 IaC work** — different files (`chaos/run-app-experiment.sh` vs `infra/`).
- T022 (`chaos/experiments.md`) is `[P]` — independent doc, writable alongside any implementation phase.

## Implementation Strategy

- **MVP = Phase 1 + Phase 3 (US1)**: the application-level runner is fully self-contained on feature 001 and delivers the repeatable demo. Ship it first.
- Then Foundational + US2 for the headline Tier 0 self-healing proof, then US3 for saturation coverage.
- Close with the hypothesis doc and the full quickstart acceptance pass.
