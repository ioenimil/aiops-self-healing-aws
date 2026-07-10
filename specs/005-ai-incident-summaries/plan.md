# Implementation Plan: AI-Assisted Incident Summaries & Anomaly Insight Capture

**Branch**: `005-ai-incident-summaries` | **Date**: 2026-07-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/005-ai-incident-summaries/spec.md`

## Summary

Add a **dedicated analysis Lambda** (`analysis/`) triggered by the *same* EventBridge alarm rule that triggers the remediation Lambda. It gathers bounded context (alarm details, last ~50 error-level app log lines via CloudWatch Logs Insights, recent ASG scaling activities), invokes Amazon Bedrock (a small, cheap model — Amazon Nova Lite, Converse API) with a grounded prompt, and posts the AI root-cause summary as a follow-up Slack message correlated by incident window. Because the analysis path is a parallel consumer of the alarm event — not a step inside the remediation flow — fail-open is structural: nothing in `remediation/` changes except audit-record enrichment. Separately, chaos experiments are re-run with DevOps Guru active and the resulting insight is exported (JSON + screenshots) into `docs/`.

## Technical Context

**Language/Version**: Python 3.12 (Lambda, matching `remediation/`); Terraform ≥ 1.9, AWS provider `~> 5.x`

**Primary Dependencies**: boto3 (`bedrock-runtime` Converse API, `logs` Insights, `autoscaling`, `cloudwatch`), stdlib `urllib` for Slack (same pattern as `remediation/slack.py`); no third-party runtime deps

**Storage**: Existing DynamoDB incidents table — analysis outcome appended to the incident item (`ai_analysis` attribute); no new tables

**Testing**: pytest with mocked deps via a `Deps` dataclass (same pattern as `remediation/decision.py`); `terraform fmt -check` / `validate` / `plan`

**Target Platform**: AWS Lambda (eu-west-1), Bedrock in eu-west-1

**Project Type**: Serverless event-driven analysis sidecar + IaC + documentation artifact

**Performance Goals**: AI summary posted to Slack within ~2 minutes of alarm trigger (log ingestion + Insights query + model call); zero added latency to remediation path

**Constraints**: Fail-open (FR-004/005): total analysis budget ≤ 120 s Lambda timeout, Insights query polled max ~30 s, Bedrock call ≤ 30 s; cost ≤ a few US cents per incident (FR-008): context truncated to ≤ ~8 K input tokens, ≤ 500 output tokens, Nova Lite pricing; one analysis per alarm trigger

**Scale/Scope**: Lab scale — a handful of incidents per chaos session; ASG max 2 instances

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Everything as Code | New Bedrock/Logs-Insights IAM, EventBridge target, Lambda, and log group all in a new `infra/modules/analysis` Terraform module; versions pinned; no console resources | ✅ PASS |
| II. Guarded Remediation | Remediation flow untouched. Analysis is read-only + Slack post (no mutating actions), so runbook guards don't apply to it; it honors the same kill switch (`/selfheal/enabled` read at start — disabled ⇒ record `skipped` and exit, FR-009) and writes its outcome onto the incident audit record (FR-006). Never silent: Slack gets either a summary or an "analysis unavailable" note (SC-001) | ✅ PASS |
| III. Hypothesis-Driven Chaos | DevOps Guru insight capture re-uses existing coded chaos experiments (feature 002) with their stop conditions; capture procedure documented in quickstart + `docs/` | ✅ PASS |
| IV. Least-Privilege Security | Analysis role: `bedrock:InvokeModel` on the single model ARN, `logs:StartQuery/GetQueryResults` on the app log group, `autoscaling:DescribeScalingActivities` (read-only, requires `*` with justifying comment), `dynamodb:UpdateItem/Query` on incidents table, `ssm:GetParameter` on kill switch. No mutating infra permissions | ✅ PASS |
| V. Observability & Signal Quality | Consumes existing rate-based alarms; structured JSON logs from the app are the evidence source; DevOps Guru stays tag-scoped; Bedrock small/cheap model (Nova Lite) per constitution | ✅ PASS |

**Post-Phase-1 re-check**: design artifacts introduce no new violations. ✅ PASS — Complexity Tracking not needed.

## Project Structure

### Documentation (this feature)

```text
specs/005-ai-incident-summaries/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/
│   ├── analysis-flow.md         # Event → context → Bedrock → Slack/audit flow
│   ├── bedrock-prompt.md        # Prompt template + response contract
│   └── slack-ai-summary.md      # Follow-up Slack message contract
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
analysis/                        # NEW: analysis Lambda (mirrors remediation/ layout)
├── __init__.py
├── handler.py                   # Lambda entrypoint: env → Config, boto3 → Deps
├── engine.py                    # Pure decision/orchestration logic (testable, Deps-injected)
├── context_gather.py            # Alarm details, Logs Insights query, ASG activities
├── bedrock.py                   # Converse API call, prompt build, response parse
├── slack.py                     # AI-summary follow-up message builder + post
└── tests/
    ├── conftest.py
    ├── test_engine.py
    ├── test_context_gather.py
    ├── test_bedrock.py
    └── test_slack.py

infra/modules/analysis/          # NEW: Terraform module
├── main.tf                      # Lambda, IAM role/policy, EventBridge target on existing alarm rule, log group
├── variables.tf
└── outputs.tf

infra/main.tf                    # + module "analysis" wiring (alarm rule ARN, table, log group, webhook)

docs/                            # NEW: evidence artifacts
├── devops-guru-insight.md       # Narrative: experiment run, insight walkthrough
├── devops-guru-insight.json     # aws devops-guru describe-insight / list-anomalies export
└── img/                         # Screenshots (insight overview, correlated metrics)

remediation/                     # UNCHANGED code paths; no edits required for fail-open
```

**Structure Decision**: Dedicated `analysis/` package + `infra/modules/analysis` module, parallel EventBridge consumer. The remediation Lambda is not modified; the analysis Lambda enriches the same DynamoDB incident item out-of-band (research.md R1).

## Complexity Tracking

No constitution violations — table intentionally empty.
