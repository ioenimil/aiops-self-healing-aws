# Implementation Plan: Automated Detection and Guarded Remediation of Error Spikes

**Branch**: `003-error-spike-remediation` | **Date**: 2026-07-07 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/003-error-spike-remediation/spec.md`

## Summary

When the ALB target 5xx rate exceeds 5% (3-of-5 one-minute datapoints, missing data not-breaching), a CloudWatch alarm state change is routed through EventBridge to a Python remediation Lambda — the decision brain. The Lambda enforces the five constitutional guards in order: kill switch (SSM Parameter `/selfheal/enabled`), idempotency/cooldown (DynamoDB, 15 min per alarm/target), delegated execution (SSM Automation document, YAML in repo, restarting `demo-app.service` with in-runbook `/health` verification), recovery verification (poll ALB target health / alarm state up to 5 min), audit record (DynamoDB incident item), and Slack notification on every outcome. Delivered as a new `infra/modules/remediation` Terraform module wired into the existing single root, plus `remediation/` Lambda source with pytest unit tests using mocked AWS clients.

## Technical Context

**Language/Version**: Python 3.12 (Lambda runtime `python3.12`; same as app), Terraform ≥ 1.9, AWS provider `~> 5.x`

**Primary Dependencies**: boto3 (bundled in Lambda runtime — no packaging step needed); `urllib3`/stdlib `urllib.request` for the Slack webhook (avoid external deps); SSM Automation document schema 0.3; existing thin-module conventions in `infra/modules/`

**Storage**: DynamoDB single table `selfheal-incidents` (on-demand billing) holding both incident audit records and the cooldown lookup (query latest incident per alarm/target); SSM Parameter Store for the kill switch `/selfheal/enabled`

**Testing**: pytest with mocked AWS clients (`unittest.mock` / stub pattern already used in `app/tests`); `terraform fmt -check` / `validate` / `plan` for IaC

**Target Platform**: AWS eu-west-1, single region, single Terraform root (`infra/`), one apply/destroy

**Project Type**: Infrastructure + serverless remediation service extending the existing lab stack (features 001/002)

**Performance Goals**: Detection-to-trigger ≤ ~3 min (alarm math); end-to-end detect→remediate→verify→notify within ~10 min demo window; Lambda timeout sized to cover runbook execution + verification polling (≤ 10 min)

**Constraints**: Free-tier-adjacent (Lambda + DynamoDB on-demand + SSM are effectively free at lab scale); no VPC attachment for the Lambda (it calls AWS APIs and Slack over the internet); Slack webhook URL is a sensitive input variable, never committed

**Scale/Scope**: 1 alarm, 1 Lambda, 1 SSM document, 1 DynamoDB table, ASG of 1–2 t3.micro instances; single Slack channel

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Gate | Status |
|-----------|------|--------|
| I. Everything as Code | All new resources (alarm, EventBridge rule, Lambda, IAM, DynamoDB, SSM parameter, SSM Automation document) in Terraform under `infra/modules/remediation`; runbook is a YAML file in the repo loaded via `file()`; versions pinned | PASS |
| II. Guarded Remediation | Lambda implements the five guards in the constitutional order: kill switch → idempotency/cooldown → runbook execution (delegated to SSM Automation — Lambda never restarts anything directly) → health verification → DynamoDB audit + Slack on every outcome | PASS |
| III. Hypothesis-Driven Chaos | No new chaos experiments; the demo reuses the existing error-spike experiment from feature 002 (`chaos/run-app-experiment.sh`, documented in `chaos/experiments.md`) | PASS (n/a) |
| IV. Least-Privilege Security | Lambda role scoped to: read one SSM parameter, read/write one DynamoDB table, start/describe one Automation document, read ALB/alarm state, describe ASG instances. Automation assume-role scoped to SendCommand on project-tagged instances. Kill switch/cooldown/audit writes limited to intended items; any unavoidable `Resource: "*"` (e.g., `cloudwatch:DescribeAlarms`) carries a justifying comment | PASS |
| V. Observability & Signal Quality | Alarm uses rate via metric math (5xx count ÷ RequestCount), 3-of-5 M-of-N evaluation, `treat_missing_data = "notBreaching"` — same pattern as the chaos stop-condition alarm; Lambda emits structured JSON logs to its CloudWatch log group | PASS |
| Cost Constraints | Lambda/DynamoDB on-demand/SSM/EventBridge at lab scale ≈ $0; all resources project-tagged and destroyed by the single root | PASS |
| Workflow & Quality Gates | Lambda decision logic type-hinted with pytest unit tests (kill switch, cooldown, escalation, success, failure branches) with mocked AWS clients; feature ends demoable per quickstart.md | PASS |

**Post-Phase-1 re-check**: PASS — design artifacts introduce no violations; Complexity Tracking empty.

## Project Structure

### Documentation (this feature)

```text
specs/003-error-spike-remediation/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output
│   ├── lambda-decision-flow.md      # trigger event, decision branches, outcomes
│   ├── runbook-restart-app.md       # SSM Automation document contract
│   └── slack-notifications.md       # message formats per outcome
└── tasks.md             # Phase 2 output (/speckit-tasks — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
remediation/
├── handler.py           # Lambda entrypoint: parse EventBridge event → run decision flow
├── decision.py          # Guard chain: kill switch, cooldown, execute, verify, record, notify
├── aws.py               # Thin boto3 client wrappers (injectable for tests)
├── slack.py             # Webhook message builders + sender (stdlib urllib)
├── runbooks/
│   └── restart-app.yaml # SSM Automation document (schemaVersion 0.3)
└── tests/
    ├── conftest.py
    ├── test_decision.py # kill switch / cooldown / escalation / success / failure branches
    └── test_slack.py    # message payload shapes per outcome

infra/
├── main.tf              # + module "remediation" wiring (alarm dims, ASG name, webhook var)
├── variables.tf         # + slack_webhook_url (sensitive), selfheal defaults
└── modules/
    └── remediation/
        ├── main.tf      # alarm, EventBridge rule/target, Lambda (archive_file zip of
        │                #   remediation/ sources), DynamoDB table, SSM parameter,
        │                #   SSM Automation document (file() on restart-app.yaml), IAM
        ├── variables.tf
        └── outputs.tf
```

**Structure Decision**: Lambda source lives in a top-level `remediation/` directory (peer of `app/`, `chaos/`, `loadgen/`) so pytest and Terraform's `archive_file` both reference it cleanly; the runbook YAML lives with the Lambda that invokes it. All AWS resources go in one new custom module `infra/modules/remediation`, following the existing custom-module pattern (observability, grafana, devops-guru, chaos), wired from the single root.

## Complexity Tracking

No constitutional violations — table intentionally empty.
