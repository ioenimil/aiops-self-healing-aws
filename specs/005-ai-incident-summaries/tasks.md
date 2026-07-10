# Tasks: AI-Assisted Incident Summaries & Anomaly Insight Capture

**Input**: Design documents from `/specs/005-ai-incident-summaries/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Included — the constitution mandates unit tests with mocked AWS clients for Lambda decision logic before a feature is done.

**Organization**: Grouped by user story. US1 (AI summary) is the MVP; US2 (fail-open) is mostly structural + validation; US3 (DevOps Guru export) is independent and operator-driven.

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup

**Purpose**: Package scaffolding and deploy-time prerequisites.

- [X] T001 Create `analysis/` package skeleton: `analysis/__init__.py`, `analysis/tests/__init__.py`, `analysis/tests/conftest.py` (fixture style mirroring `remediation/tests/conftest.py`), and `analysis/requirements-dev.txt` (pytest, boto3, mirroring `remediation/requirements-dev.txt`)
- [X] T002 [P] Verify Bedrock Amazon Nova Lite model availability in eu-west-1 (`aws bedrock list-foundation-models --region eu-west-1`), enable model access in the console if needed (one-time operator step, research.md R2), and record the chosen model id (`eu.amazon.nova-lite-v1:0`) in `infra/terraform.tfvars` + `infra/terraform.tfvars.example` as `bedrock_model_id`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Shared engine plumbing every story path relies on.

- [X] T003 Define `Config` and `Deps` dataclasses plus outcome constants (`succeeded|failed|skipped`) in `analysis/engine.py` per contracts/analysis-flow.md environment table (kill/analysis switch params, log group, ASG name, incidents table, webhook, model id, settle/poll budgets)
- [X] T004 [P] Define `AnalysisContext`, `LogLine`, `ScalingActivity` dataclasses with truncation rules (line ≤ 500 chars, bundle ≤ ~24 KB, cause ≤ 300 chars) in `analysis/context_gather.py` per data-model.md

**Checkpoint**: Package imports cleanly; user story phases can begin.

---

## Phase 3: User Story 1 — AI Root-Cause Summary in Incident Notifications (Priority: P1) 🎯 MVP

**Goal**: Alarm trigger → context gathered → Bedrock Nova Lite summary → follow-up Slack message + `ai_analysis` audit enrichment.

**Independent Test**: Inject the error-spike fault; verify the `🧠 AI analysis` Slack message cites real log evidence and the incident item carries `ai_analysis.status="succeeded"` (quickstart Scenario 1).

### Implementation

- [X] T005 [P] [US1] Implement context gathering in `analysis/context_gather.py`: alarm fields from the EventBridge event; Logs Insights `StartQuery`/`GetQueryResults` (ERROR-level filter, 15-min window + settle, `limit 50`, poll ≤ `INSIGHTS_POLL_SECONDS` at 2 s); `DescribeScalingActivities` (last 1 h, ≤ 10); each step try/except → `gather_errors` (contracts/analysis-flow.md step 3, research.md R3/R4)
- [X] T006 [P] [US1] Implement `analysis/bedrock.py`: prompt assembly (system + user message exactly per contracts/bedrock-prompt.md), `converse` call (`maxTokens=500, temperature=0.2`, 30 s read timeout, no retries), response parsing with fence-stripping, confidence coercion, parse-failure fallback (`root_cause`=raw text clipped 1200 chars, `confidence="low"`), empty-response ⇒ failure; return summary + `usage` token counts
- [X] T007 [P] [US1] Implement `analysis/slack.py`: `build_payload("ai_summary"|"ai_unavailable", data)` colored-attachment builders and never-raise `post()` per contracts/slack-ai-summary.md (style/semantics mirroring `remediation/slack.py`)
- [X] T008 [US1] Implement `engine.run()` orchestration in `analysis/engine.py`: switch checks → settle sleep → gather → no-evidence guard (prepend "No application log evidence was found for this window." when logs AND activities are empty, research.md R5) → Bedrock → Slack → audit enrichment (query latest incident item for alarm ±30 min, retry once after 30 s, `UpdateItem` `ai_analysis` map, else orphan item per data-model.md) → return outcome; top-level exception ⇒ `failed` + best-effort Slack note + best-effort audit, never re-raise (contracts/analysis-flow.md flow steps 1–7)
- [X] T009 [US1] Implement AWS adapter functions used by `engine.Deps` (Logs Insights, autoscaling describe, DynamoDB query/update/put, SSM get-parameter, Bedrock converse) in `analysis/aws.py`, and the Lambda entrypoint `analysis/handler.py` (env → `Config`, boto3 → `Deps`, JSON logging formatter mirroring `remediation/handler.py`)

### Tests (constitution-mandated)

- [X] T010 [P] [US1] Unit tests for context gathering in `analysis/tests/test_context_gather.py`: truncation rules, Insights poll timeout → `gather_errors`, empty results, scaling-activity clipping (mocked clients)
- [X] T011 [P] [US1] Unit tests for Bedrock module in `analysis/tests/test_bedrock.py`: prompt contains all context sections, strict-JSON parse, fenced-JSON parse, malformed ⇒ low-confidence fallback, empty response ⇒ failure, token usage extracted (mocked converse)
- [X] T012 [P] [US1] Unit tests for Slack builders in `analysis/tests/test_slack.py`: `ai_summary` payload fields/sections (evidence omitted when empty), `ai_unavailable` payload, `post()` returns False and never raises on HTTP error
- [X] T013 [US1] Unit tests for `engine.run()` in `analysis/tests/test_engine.py`: happy path writes `ai_analysis.status="succeeded"` + posts Slack; no-evidence guard prepends notice; incident-item retry then orphan-item fallback; audit fields (`model_id`, tokens, `latency_ms`, `posted_to_slack`) recorded (mocked Deps)

### Infrastructure

- [X] T014 [US1] Create Terraform module `infra/modules/analysis/{main.tf,variables.tf,outputs.tf}`: packaged Lambda (Python 3.12, timeout 180 s, memory 256 MB, reserved concurrency 1), its CloudWatch log group, EventBridge target on the existing alarm rule with `maximum_retry_attempts = 0`, SSM parameter `/selfheal/analysis-enabled` (default `"true"`), IAM role/policy per contracts/analysis-flow.md IAM section (justifying comments on the two non-scopable `Resource: "*"` statements), all project-tagged
- [X] T015 [US1] Wire `module "analysis"` into `infra/main.tf` (+ `bedrock_model_id` variable in `infra/variables.tf`), passing alarm rule ARN/name, app log group, ASG name, incidents table, Slack webhook; run `terraform fmt -check && terraform validate && terraform plan`

**Checkpoint**: `terraform apply` then quickstart Scenario 1 (real chaos incident → AI summary in Slack) and Scenario 2 (no-evidence grounding) pass.

---

## Phase 4: User Story 2 — Remediation Is Never Blocked by Analysis (Priority: P1)

**Goal**: Prove fail-open: broken/disabled analysis leaves remediation timeline and notifications untouched.

**Independent Test**: Break Bedrock access, inject fault, compare remediation timeline vs baseline; flip analysis switch off and confirm silence + `skipped` audit (quickstart Scenarios 3–4).

- [X] T016 [P] [US2] Unit tests for fail-open behavior in `analysis/tests/test_engine.py`: kill switch off ⇒ `skipped`, no Slack; analysis switch off ⇒ `skipped`, reason `analysis_disabled`; Bedrock exception/timeout ⇒ `failed` + `ai_unavailable` Slack note + audit `reason`; unexpected exception in gather ⇒ still proceeds/fails without raising
- [X] T017 [US2] Confirm structural fail-open: `git diff --stat` shows no changes under `remediation/`; document the invariant and the Scenario 3 validation procedure in `specs/005-ai-incident-summaries/quickstart.md` results notes (execution happens at deployed-validation time)

**Checkpoint**: quickstart Scenario 3 (broken model id ⇒ unchanged remediation timeline + unavailable note) and Scenario 4 (analysis switch) pass against the deployed stack.

---

## Phase 5: User Story 3 — Documented DevOps Guru Anomaly Insight (Priority: P2)

**Goal**: Captured, exported DevOps Guru insight in `docs/` proving ML anomaly correlation. Operator-driven (research.md R9); independent of Phases 3–4.

- [X] T018 [P] [US3] Create `docs/` scaffolding: `docs/devops-guru-insight.md` narrative skeleton (hypothesis → fault → insight → correlation sections) and `docs/img/` directory with a `.gitkeep`
- [X] T019 [US3] Verify DevOps Guru coverage (`aws devops-guru get-resource-collection --resource-collection-type AWS_TAGS`) and re-run the feature-002 error-spike experiment with a sustained 20–30 min fault window under k6 load, within experiment stop conditions (quickstart Scenario 5 steps 1–2)
- [ ] T020 [US3] *(JSON export + narrative done — 2026-07-08 insight `…AWfW4bd…` in `docs/devops-guru-insight.{json,md}`; **remaining: console screenshots into `docs/img/`**)* Poll for and export the insight: `list-insights` → `describe-insight` + `list-anomalies-for-insight` merged into `docs/devops-guru-insight.json`; capture console screenshots (insight overview + ≥ 2 correlated metric graphs) into `docs/img/`; complete the narrative in `docs/devops-guru-insight.md`. If no insight after two runs, extend baseline/fault window per research.md R9 and document the attempt

**Checkpoint**: SC-004 satisfied — `docs/` holds JSON + screenshots showing the injected anomaly correlated across ≥ 2 metrics.

---

## Phase 6: Polish & Cross-Cutting

- [X] T021 [P] Run full gates: `python -m pytest analysis/tests remediation/tests`, `terraform fmt -check`, `terraform validate`, `terraform plan` clean
- [ ] T022 [P] *(upper-bound arithmetic recorded in quickstart results notes — ≈$0.0105 worst case; **remaining: read real token counts from a deployed incident after `terraform apply`**)* Execute quickstart Scenario 6 cost check from a real incident's `ai_analysis` token counts and record the result (must be ≪ $0.05/incident, SC-005) in `specs/005-ai-incident-summaries/quickstart.md` results notes
- [X] T023 Update `README.md` architecture/feature list with the analysis Lambda and `docs/` evidence artifacts; verify CLAUDE.md Recent Changes entry reflects implemented status

---

## Dependencies

```
Phase 1 (T001–T002) ─► Phase 2 (T003–T004) ─► Phase 3 (US1: T005–T015) ─► Phase 4 (US2: T016–T017)
                                             └─(none)─► Phase 5 (US3: T018–T020) — independent, needs only deployed baseline stack
Phase 6 (T021–T023) after Phases 3–5
```

- Within US1: T005/T006/T007 parallel → T008 (needs all three) → T009 → tests T010–T012 parallel, T013 after T008; infra T014 parallel with code, T015 after T014.
- US2 depends on US1 code existing (tests extend `test_engine.py`); its deployed validation needs T015 applied.
- US3 has no code dependency on US1/US2 — only on the already-deployed chaos + DevOps Guru stack.

## Parallel Execution Examples

- **US1**: T005, T006, T007 concurrently (three separate modules); then T010, T011, T012 concurrently; T014 in parallel with all Python work.
- **Cross-story**: Phase 5 (US3 capture) can run while US1 code is being written — it only needs the existing deployed stack and DevOps Guru baseline.

## Implementation Strategy

**MVP = Phase 1 + 2 + 3 (US1)**: deployable, demoable AI summaries on real incidents. Then US2 validation (mostly test + procedure, near-zero new code) hardens the fail-open claim, and US3 delivers the evidence artifact independently. Suggested order for a solo operator: start the US3 chaos re-run early (baseline/insight latency is wall-clock bound), implement US1 while waiting, finish with US2 validation and polish.
