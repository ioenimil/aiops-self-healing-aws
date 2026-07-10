# Tasks: Automated Detection and Guarded Remediation of Error Spikes

**Input**: Design documents from `/specs/003-error-spike-remediation/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: INCLUDED — spec FR-012 and the constitution mandate unit tests for the decision-logic branches with mocked AWS clients.

**Organization**: Tasks are grouped by user story. US1 (auto-remediation happy path) is the MVP; US2 (kill switch) and US3 (cooldown) add the two guard branches; US4 validates the audit/MTTR trail.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: US1–US4 from spec.md

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Create the new source tree and Terraform module skeleton per plan.md.

- [X] T001 Create `remediation/` package skeleton: `remediation/__init__.py`, `remediation/handler.py`, `remediation/decision.py`, `remediation/aws.py`, `remediation/slack.py` (empty/type-hinted stubs), `remediation/runbooks/`, `remediation/tests/__init__.py`, `remediation/tests/conftest.py`
- [X] T002 [P] Create `infra/modules/remediation/` skeleton (`main.tf`, `variables.tf`, `outputs.tf`) with variables for project, region, alarm dimensions (`alb_arn_suffix`, `target_group_arn_suffix`), `asg_name`, `slack_webhook_url` (sensitive), cooldown/verify defaults
- [X] T003 [P] Add root wiring inputs in `infra/variables.tf` (`slack_webhook_url` sensitive, no default committed) and document it in `infra/terraform.tfvars.example`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Shared AWS resources, client wrappers, and notification plumbing every story path uses (all four outcomes need DynamoDB writes, Slack posts, and the alarm/EventBridge trigger).

**⚠️ CRITICAL**: No user story work can begin until this phase is complete.

- [X] T004 [P] Define DynamoDB table `<project>-selfheal-incidents` in `infra/modules/remediation/main.tf`: PK `alarm_target` (S), SK `detected_at` (S), `PAY_PER_REQUEST`, TTL on `ttl` attribute, per data-model.md
- [X] T005 [P] Define kill-switch SSM parameter `/selfheal/enabled` in `infra/modules/remediation/main.tf`: String, value `"true"`, `lifecycle { ignore_changes = [value] }` (research.md R3)
- [X] T006 [P] Define the 5xx-rate detection alarm `<project>-target-5xx-rate` in `infra/modules/remediation/main.tf` using metric math `(HTTPCode_Target_5XX_Count / RequestCount) * 100 > 5`, period 60 s, `evaluation_periods = 5`, `datapoints_to_alarm = 3`, `treat_missing_data = "notBreaching"`, mirroring `infra/modules/chaos/main.tf` `stop_5xx_rate` (research.md R1)
- [X] T007 Define Lambda + trigger in `infra/modules/remediation/main.tf`: `archive_file` zip of `remediation/` sources (exclude `tests/`), `aws_lambda_function` (runtime `python3.12`, handler `handler.lambda_handler`, timeout 600 s, env vars per contracts/lambda-decision-flow.md), EventBridge rule filtered to this alarm + `state.value = ["ALARM"]`, rule target + `aws_lambda_permission` (research.md R2)
- [X] T008 Define IAM in `infra/modules/remediation/main.tf`: Lambda execution role with the least-privilege statement table from contracts/lambda-decision-flow.md (justifying comments on every `Resource: "*"`), plus the `<project>-selfheal-automation` role trusted by `ssm.amazonaws.com` per contracts/runbook-restart-app.md (depends on T004–T007 resource ARNs)
- [X] T009 [P] Implement `remediation/aws.py`: injectable thin boto3 wrappers — `get_parameter`, `query_latest_incident`, `put_incident` (conditional), `update_incident`, `describe_asg_instance_ids`, `start_automation` + `get_automation_status`, `describe_target_health` — all type-hinted (research.md R9)
- [X] T010 [P] Implement `remediation/slack.py`: Block Kit payload builders for all five outcomes per contracts/slack-notifications.md + `post(webhook_url, payload)` using stdlib `urllib.request`, returning success bool, never raising (FR-011)
- [X] T011 [P] Unit tests for Slack payload builders in `remediation/tests/test_slack.py`: required fields per outcome, post() swallows HTTP/network errors
- [X] T012 Wire `module "remediation"` into `infra/main.tf` with `module.app` outputs (`alb_arn_suffix`, `target_group_arn_suffix`, `asg_name`) and `var.slack_webhook_url`; run `terraform fmt -check && terraform validate`

**Checkpoint**: Infra skeleton validates; wrappers and notifications testable in isolation.

---

## Phase 3: User Story 1 — Automatic Detection and Self-Healing of an Error Spike (Priority: P1) 🎯 MVP

**Goal**: Alarm → EventBridge → Lambda → restart runbook → verify recovery → audit record → Slack timeline, with failure escalation.

**Independent Test**: Quickstart Scenario 1 — inject error spike; within ~3 min alarm fires; service restarts; error rate recovers; Slack ✅ timeline arrives; DynamoDB record has all lifecycle timestamps.

### Implementation for User Story 1

- [X] T013 [P] [US1] Author SSM Automation document `remediation/runbooks/restart-app.yaml` (schemaVersion 0.3): inputs `InstanceIds`/`AutomationAssumeRole`/`HealthTimeoutSeconds`; step 1 `aws:runCommand` `systemctl restart demo-app.service`; step 2 `aws:runCommand` retry-poll `curl -fsS http://localhost:8000/health`, per contracts/runbook-restart-app.md
- [X] T014 [P] [US1] Upload runbook via `aws_ssm_document` (`Automation`, YAML, `file()` on restart-app.yaml) in `infra/modules/remediation/main.tf`
- [X] T015 [US1] Implement happy-path decision flow in `remediation/decision.py`: parse event → `detected_at`; resolve ASG instance IDs (zero ⇒ `escalated_no_instances` + Slack escalation); conditional-put incident item; start Automation and poll to terminal; record `remediated_at`; verify via `describe_target_health` polling with `VERIFY_TIMEOUT_SECONDS` budget; set `verified`/`outcome` (`auto_resolved` | `failed`); update audit item BEFORE Slack post; `notified` flag from post result — per contracts/lambda-decision-flow.md steps 3–6 (kill switch and cooldown enter in US2/US3)
- [X] T016 [US1] Implement `remediation/handler.py`: env config parsing, structured JSON logging, event validation (ignore non-ALARM/missing alarmName), construct clients from `aws.py`, invoke decision flow, return `{"incident_id", "outcome"}`
- [X] T017 [P] [US1] Unit tests in `remediation/tests/test_decision.py` (mocked clients): happy path ⇒ `auto_resolved` with full timeline fields; runbook failure ⇒ `failed` + escalation; verification timeout ⇒ `failed`; zero instances ⇒ `escalated_no_instances`; Slack failure ⇒ audit written, `notified=false`
- [ ] T018 [US1] Deploy (`terraform apply`) and run quickstart Scenario 1 end-to-end; fix until SC-001/SC-002 observed

**Checkpoint**: MVP — un-guarded-branch self-healing demonstrably works end-to-end.

---

## Phase 4: User Story 2 — Kill Switch Disables All Automation (Priority: P2)

**Goal**: `/selfheal/enabled` ≠ `"true"` (or unreadable) ⇒ no action, Slack ⏸️ notice, audit record `outcome=disabled`.

**Independent Test**: Quickstart Scenario 2 — set parameter to `false`, re-inject spike: no Automation execution, disabled notice in Slack, `disabled` audit record; re-enable restores remediation.

### Implementation for User Story 2

- [X] T019 [US2] Add kill-switch guard as step 1 in `remediation/decision.py`: read `KILL_SWITCH_PARAM`; any value ≠ `"true"`, missing parameter, or read exception ⇒ fail-safe disabled path (audit `action=none_disabled`, `outcome=disabled`, Slack disabled notice, stop) — per contracts/lambda-decision-flow.md step 1
- [X] T020 [P] [US2] Unit tests in `remediation/tests/test_decision.py`: value `"false"` ⇒ disabled; parameter missing ⇒ disabled (fail-safe); SSM read error ⇒ disabled (fail-safe); value `"true"` ⇒ flow proceeds
- [ ] T021 [US2] Deploy and run quickstart Scenario 2; verify SC-003 (zero remediation actions, Slack notice, audit record)

**Checkpoint**: Automation is provably stoppable without redeployment.

---

## Phase 5: User Story 3 — Cooldown Prevents Remediation Loops (Priority: P2)

**Goal**: Remediation for same alarm/target within 15 min ⇒ no second restart; Slack 🔁 "remediation loop suspected"; audit `outcome=loop_escalated`.

**Independent Test**: Quickstart Scenario 3 — remediate, re-inject within 15 min: escalation, no second Automation execution; after window elapses, remediation resumes.

### Implementation for User Story 3

- [X] T022 [US3] Add cooldown guard as step 2 in `remediation/decision.py`: query latest item for `alarm_target`; if `action=restart_runbook` within `COOLDOWN_SECONDS` ⇒ `loop_escalated` path (audit + Slack escalation, stop); treat conditional-put failure on the new item as `loop_escalated` (concurrent duplicate) — per contracts/lambda-decision-flow.md step 2 and research.md R4
- [X] T023 [P] [US3] Unit tests in `remediation/tests/test_decision.py`: recent remediation ⇒ `loop_escalated`, no runbook call; remediation older than window ⇒ proceeds; recent non-remediation record (`disabled`) does NOT block; conditional-put collision ⇒ `loop_escalated`
- [ ] T024 [US3] Deploy and run quickstart Scenario 3; verify SC-004 (escalation message, zero additional restarts)

**Checkpoint**: All five constitutional guards live; guard order kill switch → cooldown → execute → verify → record/notify enforced.

---

## Phase 6: User Story 4 — Auditable Incident History and MTTR Data (Priority: P3)

**Goal**: Every incident, all outcomes, reconstructable from DynamoDB alone; MTTR derivable for auto-resolved incidents.

**Independent Test**: Quickstart Scenario 4 — after Scenarios 1–3, query the table: complete lifecycle record per incident; `remediated_at − detected_at` computable with no other source.

### Implementation for User Story 4

- [X] T025 [P] [US4] Add `scripts/mttr-report.sh` (aws CLI + jq): scan/query `<project>-selfheal-incidents`, print per-incident lifecycle and MTTR for `auto_resolved` items (SC-005)
- [X] T026 [US4] Audit-completeness hardening in `remediation/decision.py`: wrap flow so every code path — including unexpected exceptions — writes a final `outcome` exactly once, with unit test in `remediation/tests/test_decision.py` (unexpected runbook-poll exception ⇒ item still gets terminal outcome)
- [ ] T027 [US4] Run quickstart Scenario 4 against the records produced by Scenarios 1–3; verify SC-005

**Checkpoint**: All user stories independently validated.

---

## Phase 7: Polish & Cross-Cutting Concerns

- [X] T028 [P] Document the remediation pipeline: update `README.md` (architecture: alarm → EventBridge → Lambda guards → runbook → Slack) and add runbook doc reference; note kill-switch operations (enable/disable commands from quickstart.md)
- [X] T029 [P] Add the remediation flow to `chaos/experiments.md`: update the error-spike experiment hypothesis to include expected self-healing behavior and the cooldown/kill-switch variants
- [X] T030 IAM/security review pass over `infra/modules/remediation/main.tf`: every wildcard justified, kill switch/cooldown/audit not writable beyond intended operations (FR-014), tags present on all resources
- [ ] T031 Final gates: `cd infra && terraform fmt -check -recursive && terraform validate && terraform plan` clean; `cd remediation && python -m pytest tests/ -v` all green (SC-006); full quickstart re-run of Scenarios 1–3 in sequence

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)** → **Foundational (Phase 2)** → user stories.
- **US1 (Phase 3)** requires all of Phase 2; it is the MVP.
- **US2 (Phase 4)** and **US3 (Phase 5)** edit `remediation/decision.py` guard chain — sequence them after US1 (and after each other) to avoid same-file conflicts; each remains independently *testable* via its quickstart scenario.
- **US4 (Phase 6)** depends on US1 (records must exist); T025 can start any time after Phase 2.
- **Polish (Phase 7)** last.

### Parallel Opportunities

- Phase 1: T002, T003 together (T001 first for the package tree).
- Phase 2: T004, T005, T006 (independent Terraform resources) ∥ T009, T010 (independent Python modules); T011 after T010; T007→T008→T012 sequential.
- US1: T013 ∥ (T014 after T013); T017 in parallel with T014 once T015 exists.
- US2/US3: test tasks (T020, T023) parallel with their deploy tasks.
- Phase 7: T028 ∥ T029.

### Parallel Example: Phase 2

```bash
# Terraform resources and Python modules touch different files:
Task: "DynamoDB incidents table in infra/modules/remediation/main.tf"   # T004
Task: "Kill-switch SSM parameter in infra/modules/remediation/main.tf"  # T005 (same file — batch with T004 in one edit session)
Task: "boto3 wrappers in remediation/aws.py"                            # T009
Task: "Slack builders in remediation/slack.py"                          # T010
```

---

## Implementation Strategy

**MVP first**: Phases 1–3 (T001–T018) deliver demoable self-healing (quickstart Scenario 1). **Stop and validate** before adding guards.

**Incremental**: add US2 (kill switch) → validate Scenario 2 → add US3 (cooldown) → validate Scenario 3 → US4 audit tooling → polish. Each phase ends demoable, per the constitution's workflow gate.

**Note on guard order**: the constitution fixes the runtime order (kill switch → cooldown → execute → verify → record → notify). Build order is intentionally reversed for the first two guards (happy path first, guards prepended after) because guards are unobservable until there is a remediation to guard.
