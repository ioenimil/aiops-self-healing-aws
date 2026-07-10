# Tasks: Tiered Escalation & CPU-Saturation Remediation

**Input**: Design documents from `/specs/004-tiered-escalation-remediation/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Included — the constitution mandates unit tests (mocked AWS clients) for all decision logic before a feature is done.

**Organization**: Tasks grouped by user story. US1 = saturation scale-out, US2 = escalation ladder, US3 = automated scale-in, US4 = chaos docs.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

**Purpose**: No new projects or tooling — this feature extends existing code. Only baseline verification.

- [X] T001 Verify the 003 baseline is green before touching it: `python -m pytest remediation/` and `terraform -chdir=infra fmt -check && terraform -chdir=infra validate` (fix any pre-existing drift first)

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Shared plumbing every story builds on — failure-class routing, ladder-aware incident record, event dispatch, and the capacity runbook. No story works without these.

- [X] T002 Write failing unit tests for the ladder engine core in remediation/tests/test_decision.py: alarm→class routing via `ALARM_CLASS_MAP` (unknown alarm ⇒ `ignored`), per-class ladder selection (`error_rate`/`saturation`/`scale_in` per data-model.md), `attempts[]` append + `status`/`ladder_position` fields, kill switch re-checked per rung, continuation-event parsing (contracts/lambda-ladder-flow.md)
- [X] T003 Generalize remediation/decision.py: add `failure_class`, `status`, `ladder_position`, `attempts` to the incident record; introduce a rung-execution function (guards 1–5 for one rung) and ladder tables; keep 003 top-level `action`/`outcome` semantics and cooldown query unchanged (research R6, R8)
- [X] T004 Extend remediation/decision.py `Config`/event handling for the three event shapes (alarm | `selfheal.continuation` | `selfheal.scale-in-check`) with duplicate-continuation guard via conditional update on `status=open AND ladder_position=expected` (contracts/lambda-ladder-flow.md)
- [X] T005 [P] Extend remediation/aws.py: `get_desired_capacity`/in-service count (DescribeAutoScalingGroups), `describe_alarm_states` (DescribeAlarms), `invoke_self_async` (Lambda Invoke Event), conditional attempt-append update expression for the incidents table
- [X] T006 [P] Author remediation/runbooks/set-asg-capacity.yaml per contracts/runbook-set-asg-capacity.md: inputs AsgName / DesiredCapacity (allowedValues "1","2") / AutomationAssumeRole; SetDesiredCapacity (HonorCooldown false) then waitForAwsResourceProperty until InService count == DesiredCapacity (480 s timeout)
- [X] T007 Update remediation/handler.py: dispatch on event shape, bind new Deps (capacity, alarm states, self-invoke), new env vars (`ALARM_CLASS_MAP`, `CAPACITY_RUNBOOK_NAME`, `LAMBDA_ARN`, `SCALE_IN_RECOVERY_SECONDS`), make T002 tests pass
- [X] T008 Terraform foundational wiring in infra/modules/remediation/main.tf + variables.tf + outputs.tf: upload set-asg-capacity document; automation-role IAM (`autoscaling:SetDesiredCapacity` scoped to ASG ARN; `DescribeAutoScalingGroups` on `Resource:"*"` with justifying comment per research R9); Lambda-role IAM (self-invoke on own ARN only, `cloudwatch:DescribeAlarms` on the two alarm ARNs, start-execution on the new document); render new Lambda env; new variables (cpu threshold/window, scale-in window) and outputs
- [X] T009 Run `terraform -chdir=infra fmt -check && terraform -chdir=infra validate && terraform -chdir=infra plan` and `python -m pytest remediation/` — foundation green

**Checkpoint**: Ladder engine + runbook + IAM exist; user stories can proceed (US1–US3 in parallel if staffed).

---

## Phase 3: User Story 1 — Automatic scale-out on CPU saturation (Priority: P1) 🎯 MVP

**Goal**: Sustained CPU ≥ 80% (~5 min) triggers a guarded scale-out 1→2, verified, audited, notified — zero human action.

**Independent Test**: quickstart.md Scenario 1 — run the CPU-stress experiment; observe alarm → scale-out → verified recovery → DynamoDB item (`failure_class=saturation`, `outcome=auto_resolved`) → green Slack message. Short bursts trigger nothing (SC-006).

- [X] T010 [P] [US1] Write failing unit tests in remediation/tests/test_decision.py for the saturation rung: scale-out via capacity runbook, verify requires all-healthy AND in-service==2, at-max-capacity ⇒ attempt `blocked` and ladder advances, saturation ladder has no restart rung
- [X] T011 [US1] Implement the `scale_out_runbook` rung in remediation/decision.py (capacity check → runbook with DesiredCapacity=2 → poll → verify → audit/notify), making T010 pass
- [X] T012 [P] [US1] Add `rung_resolved`/`rung_failed`/`rung_blocked` payloads with `attempt N/M: <action>` labels to remediation/slack.py per contracts/slack-notifications-v2.md, with unit tests in remediation/tests/test_slack.py
- [X] T013 [P] [US1] Terraform CPU alarm in infra/modules/remediation/main.tf: `<project>-asg-cpu-high` on AWS/EC2 CPUUtilization Average, dimension AutoScalingGroupName, ≥ var.cpu_threshold_pct (80), period 60, 4-of-5 datapoints, treat_missing_data notBreaching; add it to the EventBridge alarm rule pattern and to `ALARM_CLASS_MAP` (research R1, R4)
- [X] T014 [P] [US1] Enable detailed monitoring on the launch template in infra/modules/app (1-minute CPU metrics; research R1)
- [ ] T015 [US1] Validate: `python -m pytest remediation/`, `terraform -chdir=infra plan` clean; then deploy and run quickstart.md Scenario 1 + Scenario 4 guard checks (kill switch, cooldown, at-max) against the live stack

**Checkpoint**: Saturation self-heals end-to-end — demoable MVP.

---

## Phase 4: User Story 2 — Escalation ladder for error-rate incidents (Priority: P2)

**Goal**: Failed restart verification escalates to scale-out; failed scale-out escalates to a high-urgency `<!channel>` Slack page carrying full incident context. Every rung visible in the incident record and Slack.

**Independent Test**: quickstart.md Scenario 2 — force verification failures (re-apply fault after each remediation); observe restart → scale-out → page, one DynamoDB item with 3 attempts, `status=escalated`, all Slack messages sharing one `incident_id`.

- [X] T016 [P] [US2] Write failing unit tests in remediation/tests/test_decision.py for ladder advancement: restart-fails ⇒ continuation self-invoke with position 1, scale-out-fails ⇒ page inline, self-invoke failure ⇒ page inline fallback, duplicate continuation ⇒ no-op, kill switch flipped mid-ladder ⇒ attempt `blocked` + suppression close, page POST failure still records `status=escalated`/`outcome=escalated_paged`, escalated incidents never continued, cooldown-expiry re-arm opens a fresh incident
- [X] T017 [US2] Implement ladder advancement + continuation flow in remediation/decision.py (async self-invoke between rungs, `page_human` terminal rung, `escalated_paged` outcome), making T016 pass
- [X] T018 [P] [US2] Implement the `paged` payload in remediation/slack.py per contracts/slack-notifications-v2.md: `<!channel>` in top-level text, red attachment with attempts table, current capacity/target health, cooldown-expiry timestamp, kill-switch snippet; unit tests in remediation/tests/test_slack.py (FR-007)
- [ ] T019 [US2] Validate: full pytest suite green; deploy and run quickstart.md Scenario 2 forced-failure walk against the live stack, confirming the DynamoDB attempts trail and the Slack narrative (SC-002, SC-003, SC-004)

**Checkpoint**: No incident can end silently — every path terminates in verified recovery or a page.

---

## Phase 5: User Story 3 — Automated scale-in after sustained recovery (Priority: P3)

**Goal**: 15 minutes of healthy, incident-free operation at desired 2 triggers a guarded scale-in back to 1, audited and notified.

**Independent Test**: quickstart.md Scenario 3 — after a scale-out, wait ≥ 15 quiet minutes; observe the `scale-in#<asg>` incident item (`outcome=scaled_in`), green Slack message, desired/in-service = 1; any incident during the window resets the clock.

- [X] T020 [P] [US3] Write failing unit tests in remediation/tests/test_decision.py for the scale-in check: silent no-op when desired≠2 / any alarm not OK / targets unhealthy / any incident touched within 15 min; recovery-clock reset; full guard sequence when preconditions hold; scale-in failure notifies but never pages; own PK `scale-in#<asg>` and 15-min cooldown
- [X] T021 [US3] Implement the scale-in check flow in remediation/decision.py per contracts/lambda-ladder-flow.md (preconditions → guards → capacity runbook DesiredCapacity=1 → verify healthy AND in-service==1 → audit `scaled_in` → notify), making T020 pass; add `scaled_in`/`scale_in_failed` payloads to remediation/slack.py
- [X] T022 [P] [US3] Terraform scheduled trigger in infra/modules/remediation/main.tf: EventBridge rule rate(5 minutes) → Lambda with input `{"source":"selfheal.scale-in-check"}` + Lambda permission
- [ ] T023 [US3] Validate: pytest green, `terraform -chdir=infra plan` clean; deploy and run quickstart.md Scenario 3 including the reset check (SC-005, FR-011)

**Checkpoint**: Cost returns to baseline automatically; all three automation paths live.

---

## Phase 6: User Story 4 — CPU chaos experiment results documented (Priority: P4)

**Goal**: `chaos/experiments.md` records executed CPU-experiment results through the new saturation path.

**Independent Test**: Read chaos/experiments.md — CPU experiments show hypothesis, observed detection/remediation behavior, and verdict consistent with real runs.

- [ ] T024 [US4] Update chaos/experiments.md: revise the CPU experiment hypotheses to expect the saturation remediation path (alarm → scale-out → verify → notify, then auto scale-in), and record the observed results from the US1 Scenario 1 run and the US2 forced-failure run with dates, execution/incident IDs, and hypothesis verdicts (FR-014)

---

## Phase 7: Polish & Cross-Cutting Concerns

- [X] T025 [P] Update README architecture/flow description and the remediation runbook docs for the two failure classes, the ladder, paging, and scale-in
- [X] T026 [P] Reconcile specs/004-tiered-escalation-remediation/quickstart.md with as-built names/commands (alarm names, runbook name, schedule) so a reviewer can replay it verbatim
- [ ] T027 Final gates: `python -m pytest remediation/ app/`, `terraform -chdir=infra fmt -check && terraform -chdir=infra validate && terraform -chdir=infra plan` (no unexpected drift), and a full quickstart.md Scenario 1–5 pass recorded

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1** → **Phase 2** → user stories. Phase 2 blocks all stories.
- **US1 (Phase 3)**: only needs Phase 2. **US2 (Phase 4)**: needs Phase 2; live validation (T019) exercises the scale-out rung, so implementation-complete US1 (T011) must precede it. **US3 (Phase 5)**: needs Phase 2; live validation (T023) starts from a scaled-out state (US1 deployed).
- **US4 (Phase 6)**: needs US1 (and ideally US2) executed against the live stack — it documents their results.
- **Phase 7**: after all stories.

### Within stories

Tests written first and failing → implementation → Slack/Terraform in parallel → validate. Terraform tasks (T008, T013, T022) all edit infra/modules/remediation/main.tf — do not run those specific tasks concurrently.

### Parallel Opportunities

- Phase 2: T005, T006 in parallel after T002; T008 after T007.
- US1: T010, T012, T013, T014 in parallel; T011 after T010.
- US2: T016 ∥ T018; T017 after T016.
- US3: T020 ∥ T022; T021 after T020.
- Phase 7: T025 ∥ T026.
- With staffing, US1/US2/US3 code (not live validation) can proceed in parallel after Phase 2, except the shared-file caveat above and both US1/US2 touching decision.py/test_decision.py — coordinate or serialize edits to those files.

## Parallel Example: User Story 1

```bash
# After T010's tests exist and fail:
Task: "T012 rung payloads in remediation/slack.py + tests"
Task: "T013 CPU alarm in infra/modules/remediation/main.tf"
Task: "T014 detailed monitoring in infra/modules/app"
# Meanwhile: T011 implements the scale-out rung in remediation/decision.py
```

## Implementation Strategy

**MVP first**: Phases 1–3 (T001–T015) deliver the demoable saturation self-heal — stop, validate Scenario 1, demo. Then US2 (the ladder + page), then US3 (scale-in), then docs and polish. Each story is independently validated against the live stack via its quickstart scenario before moving on; commit after each task or logical group.
