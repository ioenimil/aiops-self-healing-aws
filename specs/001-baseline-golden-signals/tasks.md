---
description: "Task list for Baseline Platform with Golden Signal Observability"
---

# Tasks: Baseline Platform with Golden Signal Observability

**Input**: Design documents from `/specs/001-baseline-golden-signals/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/app-api.md, contracts/observability.md, quickstart.md

**Tests**: App-level pytest tasks are INCLUDED — research.md R11 explicitly mandates pytest for chaos-state logic and endpoint behavior, and plan.md lists `app/tests/`. IaC gates are `terraform fmt -check` / `validate` / `plan` (not unit tests).

**Organization**: Tasks are grouped by user story to enable independent implementation and testing.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (US1–US4)
- Exact file paths are included in every task

## Path Conventions

Per plan.md: `app/` (FastAPI service + tests), `infra/` (single Terraform root + `modules/`), `loadgen/` (k6), `scripts/` (curl helpers). Single region `eu-west-1`.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Repository scaffolding and pinned-version foundation shared by all stories

- [X] T001 Create top-level directory structure per plan.md: `app/tests/`, `infra/modules/{network,app,observability,grafana/files,devops-guru}/`, `loadgen/`, `scripts/`
- [X] T002 [P] Create `infra/versions.tf` pinning Terraform ≥ 1.9, AWS provider `~> 5.x`, and module versions (`terraform-aws-modules/vpc ~> 5.x`, `/alb ~> 9.x`, `/autoscaling ~> 8.x`) per research.md R1
- [X] T003 [P] Create `infra/variables.tf` (project name, region default `eu-west-1`, instance_type `t3.micro`, grafana_admin_password [sensitive], asg desired/min/max, tag config) and `infra/terraform.tfvars.example` per quickstart.md §1
- [X] T004 [P] Create `app/requirements.txt` (fastapi, uvicorn[standard], pytest, httpx) per research.md R3/R11
- [X] T005 [P] Add `.gitignore` entries for Terraform (`.terraform/`, `*.tfstate*`, `terraform.tfvars`) and Python (`__pycache__/`, `.pytest_cache/`) at repo root

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Terraform root wiring, provider/default-tags, and the network any AWS resource depends on

**⚠️ CRITICAL**: No user story infra can be provisioned until this phase is complete

- [X] T006 Create `infra/main.tf` root skeleton: AWS provider block (region `eu-west-1`) with `default_tags` applying the project tag AND the `devops-guru-<project>` tag key to every resource per research.md R8 / FR-014
- [X] T007 Create `infra/modules/network/` thin wrapper over `terraform-aws-modules/vpc/aws`: one VPC, 2 public subnets across 2 AZs, public IPs, project-tagged; expose `vpc_id`, `public_subnet_ids` outputs per research.md R2 / data-model.md
- [X] T008 Wire the network module into `infra/main.tf` and create `infra/outputs.tf` with placeholder/real outputs `alb_dns_name`, `grafana_url`, `app_log_group`, `asg_name` per contracts/observability.md
- [X] T009 Verify foundation: run `terraform fmt -check`, `terraform init`, and `terraform validate` in `infra/` — must pass before any user story

**Checkpoint**: Terraform root initializes and validates; VPC defined — user stories can now begin

---

## Phase 3: User Story 1 - Deploy the whole platform from code (Priority: P1) 🎯 MVP

**Goal**: One `terraform apply` brings up the FastAPI app in an ASG (desired 1/max 2) behind an ALB health-checking `/health`, self-healing on instance failure; one `terraform destroy` removes everything.

**Independent Test**: From a clean account, `terraform apply`; `curl $APP_URL/` returns `{"message":"ok",...}` and `curl $APP_URL/health` returns healthy; terminate the instance and confirm ASG restores service; `terraform destroy` leaves no stack resources.

### Tests for User Story 1

> Write these FIRST and confirm they FAIL before implementing main.py

- [X] T010 [P] [US1] Write `app/tests/test_endpoints.py` covering `GET /` → 200 `{"message":"ok","instance_id":...}` and `GET /health` → 200 `{"status":"healthy",...}` per contracts/app-api.md

### Implementation for User Story 1

- [X] T011 [P] [US1] Implement `app/logging_config.py`: structured JSON formatter emitting RequestLogEntry fields (timestamp, level, method, path, status, duration_ms, instance_id, chaos) per data-model.md / research.md R4
- [X] T012 [US1] Implement `app/main.py` FastAPI app with `GET /` and `GET /health` (instance_id from EC2 metadata, fallback for local) and a per-request middleware emitting one JSON log line via `logging_config` per FR-001/FR-005; make T010 pass
- [X] T013 [P] [US1] Create `app/Dockerfile` (python:3.12-slim, install requirements, run uvicorn) and `app/docker-compose.yml` using the Docker `awslogs` logging driver targeting log group `/<project>/app`, region `eu-west-1` per research.md R3/R4
- [X] T014 [US1] Create `infra/modules/app/` — IAM instance role/profile (scoped `logs:CreateLogStream`/`PutLogEvents` on the app log group; any `Resource:"*"` carries a justifying comment) per FR-005 / Principle IV
- [X] T015 [US1] In `infra/modules/app/`, add launch template (AL2023 t3.micro) with user-data that installs Docker + Compose plugin, delivers app source, writes `docker-compose.yml`, and registers systemd unit `demo-app.service` running `docker compose up` per research.md R3
- [X] T016 [US1] In `infra/modules/app/`, add ALB + target group (HTTP :80, health check `GET /health`, healthy 2 / unhealthy 2 / interval 15s) via `terraform-aws-modules/alb`, and security groups (app instances accept only ALB traffic on app port) per data-model.md / research.md R2
- [X] T017 [US1] In `infra/modules/app/`, add ASG (desired 1 / min 1 / max 2, health check type ELB, spans both public subnets) via `terraform-aws-modules/autoscaling`; expose `asg_name`, `alb_dns_name` outputs per FR-006
- [X] T018 [US1] Wire the app module into `infra/main.tf`, set the real `alb_dns_name` and `asg_name` root outputs, and create `scripts/chaos.sh` curl-wrapper stub for later use per contracts/observability.md
- [X] T019 [US1] Validate US1: `terraform fmt -check` + `validate` + `plan` succeed; run quickstart.md §1 (apply, curl `/` and `/health`) and §4 (terminate instance → ASG replaces, service restored)

**Checkpoint**: App is deployable, serving, self-healing, and destroyable from code — MVP complete

---

## Phase 4: User Story 2 - Observe the four Golden Signals live (Priority: P2)

**Goal**: A pre-provisioned Grafana dashboard shows latency p50/p95/p99, request count, 5xx error *rate* (metric math), CPU %, and memory % with live data within 5 minutes of traffic.

**Independent Test**: With the load generator running against the US1 deployment, open the pre-provisioned Grafana dashboard and confirm all five panels show fresh, non-empty data within 5 minutes; error panel shows a percentage, not a count.

### Implementation for User Story 2

- [X] T020 [P] [US2] Create `infra/modules/observability/`: app log group `/<project>/app` (retention 7 days) and SSM Parameter holding CloudWatch Agent JSON config (`mem_used_percent` at 60s, `append_dimensions`/`aggregation_dimensions` = `AutoScalingGroupName`) per research.md R5 / contracts/observability.md; expose `app_log_group` output
- [X] T021 [US2] Extend `infra/modules/app/` user-data to install the CloudWatch Agent and fetch its config via `amazon-cloudwatch-agent-ctl -a fetch-config -c ssm:<param>`; add `ssm:GetParameter` + `cloudwatch:PutMetricData` to the instance role (justify any `*`) per research.md R5 / FR-007
- [X] T022 [P] [US2] Create `infra/modules/grafana/files/datasource.yml` (CloudWatch data source, instance-role auth, region `eu-west-1`) and `infra/modules/grafana/files/dashboard-provider.yml` per research.md R7
- [X] T023 [P] [US2] Create `infra/modules/grafana/files/golden-signals.json` (UID `golden-signals`) with 5 panels: latency p50/p95/p99 (`TargetResponseTime`), traffic (`RequestCount` Sum), error rate `FILL(HTTPCode_Target_5XX_Count,0)/RequestCount*100` with no-value handling, CPU % (`CPUUtilization` by ASG), memory % (`mem_used_percent` by ASG) per contracts/observability.md / FR-009/FR-010; templated for region/ALB/ASG identifiers
- [X] T024 [US2] Create `infra/modules/grafana/` EC2 (t3.micro) + read-only IAM role (`cloudwatch:GetMetricData/ListMetrics/GetMetricStatistics`, `logs` read, `ec2:DescribeInstances/Regions`, `tag:GetResources`; `Resource:"*"` entries carry justifying comments) + user-data installing Grafana OSS and file-provisioning datasource/dashboard; admin password from sensitive var; security group opens :3000 per research.md R7 / FR-008 / Principle IV
- [X] T025 [US2] Wire observability + grafana modules into `infra/main.tf`; set root outputs `grafana_url` and `app_log_group`; pass ALB/target-group/ASG identifiers into the dashboard template per contracts/observability.md
- [X] T026 [US2] Validate US2: `terraform fmt -check`/`validate`/`plan`; run quickstart.md §2 (start loadgen, open dashboard, confirm all 5 panels populate within 5 min) and §6 (structured logs present in log group)

**Checkpoint**: Golden Signals are visible and trusted on a dashboard that exists at first login

---

## Phase 5: User Story 3 - Inject controllable faults and see them in the signals (Priority: P3)

**Goal**: Chaos endpoints (`/chaos/errors`, `/chaos/latency`, `/chaos/cpu`, `/chaos/reset`) with validated params and per-instance in-memory state visibly move the dashboard panels; faults never touch `/health` or `/chaos/*`.

**Independent Test**: With loadgen running, `POST /chaos/errors?rate=0.5` → error-rate panel rises to ~50%, `reset` returns it to baseline; latency and CPU faults move their panels; out-of-range params return 422 with state unchanged.

### Tests for User Story 3

> Write these FIRST and confirm they FAIL before implementing chaos logic

- [X] T027 [P] [US3] Write `app/tests/test_chaos.py`: param validation (rate>1, rate<0, negative ms/seconds → 422, state unchanged), error-rate statistical behavior (seeded RNG ≈ rate), reset clears all state, `/health` and `/chaos/*` exempt from faults per contracts/app-api.md / data-model.md invariants

### Implementation for User Story 3

- [X] T028 [P] [US3] Implement `app/chaos.py`: in-memory `ChaosState` (error_rate float, latency_ms int, cpu_burn_until timestamp|null) with validation bounds (rate 0–1, ms 0–30000, seconds 0–300) and a daemon CPU-burn thread that exits at its deadline per data-model.md / research.md R10
- [X] T029 [US3] Extend `app/main.py`: add `POST /chaos/errors`, `/chaos/latency`, `/chaos/cpu`, `/chaos/reset` returning the contract shapes/422s; apply `error_rate` + `latency_ms` to `GET /` only (exempt `/health` and `/chaos/*`); include chaos flags in the request log line; make T027 pass per FR-002/FR-003/FR-004
- [X] T030 [US3] Flesh out `scripts/chaos.sh` with curl wrappers for each chaos endpoint (+ optional loop across instances) per contracts/app-api.md cross-cutting note
- [X] T031 [US3] Validate US3: `pytest` green; run quickstart.md §3 (errors→~50% panel, latency→percentile rise, cpu→CPU panel rise, reset→baseline, invalid params→422, `/health` stays 200)

**Checkpoint**: Faults are controllable and demonstrably visible in the signals; reset and health exemption verified

---

## Phase 6: User Story 4 - Anomaly-detection baselining starts on day one (Priority: P4)

**Goal**: Amazon DevOps Guru is enabled at first apply, scoped by `AWS_TAGS` to `devops-guru-<project>` only — never account-wide.

**Independent Test**: After provisioning, `aws devops-guru get-resource-collection --resource-collection-type AWS_TAGS` lists the `devops-guru-<project>` tag key and no account-wide coverage.

### Implementation for User Story 4

- [X] T032 [US4] Create `infra/modules/devops-guru/` with `aws_devopsguru_resource_collection` type `AWS_TAGS`, tag key `devops-guru-<project>` per research.md R8 / FR-012 (relies on the default tag from T006 being present on all resources)
- [X] T033 [US4] Wire the devops-guru module into `infra/main.tf`; `terraform fmt -check`/`validate`/`plan`; run quickstart.md §5 to confirm tag-scoped coverage only per SC-006

**Checkpoint**: All four user stories independently functional; baseline clock started

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: Load generator, docs, and full end-to-end validation across all stories

- [X] T034 [P] Create `loadgen/steady-traffic.js`: k6 constant-arrival-rate ~10 req/s `GET /` reading `APP_URL` env var, runs until stopped, rate independent of latency, small p95 sanity threshold per research.md R9 / FR-011
- [X] T035 [P] Update repo `README`/docs pointing to quickstart.md and summarizing apply/destroy + operator load-gen workflow
- [ ] T036 Full end-to-end pass of quickstart.md §1–§7 (provision → signals → chaos → self-heal → DevOps Guru → logs → teardown) validating SC-001 through SC-006
- [X] T037 Final IaC gate across the whole root: `terraform fmt -check`, `terraform validate`, `terraform plan` clean; confirm every resource carries the project + `devops-guru-<project>` tags (FR-014) and every `Resource:"*"` has a justifying comment (Principle IV)

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — start immediately
- **Foundational (Phase 2)**: Depends on Setup — BLOCKS all user stories
- **User Stories (Phase 3–6)**: All depend on Foundational
  - US1 (P1) is the deployment MVP; US2/US3/US4 build on the running stack
  - US2 needs the ASG/ALB from US1 to have metrics to chart; US3 needs the app from US1 to add chaos routes; US4 only needs the default tag from T006
- **Polish (Phase 7)**: Depends on the user stories being demoed (T036/T037 need everything)

### User Story Dependencies

- **US1 (P1)**: Depends only on Foundational — self-contained deployment MVP
- **US2 (P2)**: Extends US1's app module (CW Agent user-data) and needs a running app for live data; independently testable via loadgen + dashboard
- **US3 (P3)**: Extends US1's `app/main.py` with chaos routes; independently testable via pytest and (for panel movement) US2's dashboard
- **US4 (P4)**: Independent of US2/US3; relies on the T006 default tag; independently testable via the AWS CLI

### Within Each User Story

- Tests (T010, T027) written and failing before their implementation
- App code before Docker packaging; IAM before launch template; launch template + ALB before ASG; modules before root wiring; validation last

### Parallel Opportunities

- Setup: T002, T003, T004, T005 in parallel (distinct files)
- US1: T010 (test) ∥ T011 (logging) ∥ T013 (Docker) — different files; T012 after T010/T011
- US2: T020 ∥ T022 ∥ T023 (distinct module files) before T024/T025
- US3: T027 (test) ∥ T028 (chaos.py) before T029
- Polish: T034 ∥ T035
- With capacity, after Phase 2 different developers can take US1/US4 in parallel; US2 and US3 start once US1's app+ASG exist

---

## Parallel Example: User Story 1

```bash
# Launch these together (different files, no interdependencies):
Task: "Write app/tests/test_endpoints.py"                 # T010
Task: "Implement app/logging_config.py"                   # T011
Task: "Create app/Dockerfile + app/docker-compose.yml"    # T013
# Then T012 (main.py) depends on T010 + T011
```

---

## Implementation Strategy

### MVP First (User Story 1 only)

1. Phase 1 Setup → 2. Phase 2 Foundational → 3. Phase 3 US1
4. **STOP and VALIDATE**: quickstart.md §1 + §4 (serving + self-healing + teardown)
5. Demo the deployable, self-healing platform

### Incremental Delivery

1. Setup + Foundational → foundation ready
2. US1 → deployable self-healing app (MVP)
3. US2 → Golden Signals dashboard live
4. US3 → controllable chaos moving the signals
5. US4 → DevOps Guru baseline started
6. Polish → loadgen, docs, full quickstart pass

---

## Notes

- [P] = different files, no incomplete-task dependency
- Every IaC change re-runs `terraform fmt -check` / `validate` / `plan` (the IaC test gate); app changes re-run `pytest`
- Chaos faults must never affect `/health` or `/chaos/*` (Principle III / spec edge cases)
- Error metrics are rates via metric math, never raw counts (Principle V)
- Any `Resource:"*"` in IAM requires a justifying comment (Principle IV)
- Commit after each task or logical group
