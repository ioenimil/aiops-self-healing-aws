# Implementation Plan: Tiered Escalation & CPU-Saturation Remediation

**Branch**: `004-tiered-escalation-remediation` | **Date**: 2026-07-07 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/004-tiered-escalation-remediation/spec.md`

## Summary

Extend the 003 guarded self-healing pipeline with (a) a second failure class — CPU saturation, detected by a fleet-average CPU ≥ 80% / ~5 min M-of-N alarm and remediated by ASG scale-out 1→2 via a new parameterized `set-asg-capacity` SSM runbook; (b) a per-class escalation ladder (error-rate: restart → scale-out → human page; saturation: scale-out → human page) executed one rung per Lambda invocation, chained by async self-invocation, with every rung appended to the incident's `attempts` list; (c) automated, guarded scale-in back to desired 1 after 15 minutes of verified recovery, driven by a 5-minute EventBridge schedule; and (d) executed-results documentation for the CPU chaos experiments. All five constitutional guards apply to every rung and to scale-in. Design decisions in [research.md](research.md).

## Technical Context

**Language/Version**: Python 3.12 (Lambda), Terraform ≥ 1.9 / AWS provider `~> 5.x`, SSM Automation YAML schema 0.3

**Primary Dependencies**: existing `remediation/` package (decision.py/aws.py/slack.py/handler.py), `infra/modules/remediation`, boto3 (Lambda runtime), EventBridge (alarm rule + new scheduled rule), DynamoDB incidents table, Slack incoming webhook

**Storage**: existing DynamoDB table `<project>-selfheal-incidents` (extended attributes, no schema/key change)

**Testing**: pytest with mocked `Deps` (extend `remediation/tests/`), `terraform fmt -check` / `validate` / `plan`

**Target Platform**: AWS eu-west-1; ASG of t3.micro (AL2023) behind ALB, desired 1 / max 2

**Project Type**: Infrastructure + serverless remediation logic (existing repo layout)

**Performance Goals**: rung execution ≤ Lambda timeout with margin (each rung ≤ ~13 min incl. instance boot for scale-out verify); saturation detected within ~6 min of sustained load; scale-in within 20 min of sustained recovery

**Constraints**: never exceed 2 instances (ASG max = 2 is the hard backstop); free-tier-adjacent cost (detailed monitoring on a handful of metrics only); guards non-bypassable; no manual AWS changes

**Scale/Scope**: single ASG, two alarms, 3-rung max ladder; ~4 new/changed Terraform resources groups, ~1 new runbook, decision.py generalization + tests

## Constitution Check

*GATE: evaluated against constitution v1.0.0 — PASS (pre-Phase-0 and re-checked post-Phase-1).*

| Principle | Status | Evidence |
|---|---|---|
| I — Everything as Code | PASS | New alarm, schedule, runbook upload, IAM, Lambda env all in `infra/modules/remediation`; runbook YAML versioned in `remediation/runbooks/`; no console changes. |
| II — Guarded Remediation | PASS | Every rung and scale-in runs kill switch → cooldown/idempotency → delegated runbook → verify → audit → notify, in order (contracts/lambda-ladder-flow.md). Lambda never mutates the ASG directly — `set-asg-capacity` runbook is the hands. Escalation to human on cooldown conflict preserved. |
| III — Hypothesis-Driven Chaos | PASS | Reuses existing bounded `/chaos/cpu` and FIS stress experiments; experiments.md updated with hypotheses/results (FR-014); no new fault types. |
| IV — Least-Privilege Security | PASS | New IAM scoped to ASG/alarm/Lambda ARNs; sole `Resource: "*"` is `autoscaling:DescribeAutoScalingGroups` (AWS limitation) with justifying comment (research R9). Guards not bypassable by the remediation path. |
| V — Observability & Signal Quality | PASS | CPU alarm is M-of-N (4-of-5 × 60 s), explicit `notBreaching` missing-data handling, fleet-average metric; structured JSON logs retained. |

**Post-design re-check (Phase 1)**: no violations introduced; Complexity Tracking empty.

## Project Structure

### Documentation (this feature)

```text
specs/004-tiered-escalation-remediation/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output
│   ├── lambda-ladder-flow.md
│   ├── runbook-set-asg-capacity.md
│   └── slack-notifications-v2.md
└── tasks.md             # Phase 2 output (/speckit-tasks — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
remediation/
├── decision.py                     # MODIFIED: failure-class routing, ladder engine, continuation + scale-in-check flows
├── handler.py                      # MODIFIED: event-type dispatch (alarm | continuation | scale-in-check), new env/Deps bindings
├── aws.py                          # MODIFIED: describe ASG desired capacity, describe alarm states, async self-invoke
├── slack.py                        # MODIFIED: rung-labelled messages, `paged` high-urgency payload, scale-in/out payloads
├── runbooks/
│   ├── restart-app.yaml            # unchanged
│   └── set-asg-capacity.yaml       # NEW: SetDesiredCapacity + wait-for-in-service (scale-out & scale-in)
└── tests/
    ├── test_decision.py            # MODIFIED: ladder, saturation, continuation, scale-in, guard-order tests
    └── test_slack.py               # MODIFIED: page + rung payload tests

infra/modules/remediation/
├── main.tf                         # MODIFIED: CPU alarm, EventBridge rule for it, scale-in schedule, runbook upload, IAM, Lambda env (alarm→class map, ladder config)
├── variables.tf                    # MODIFIED: cpu threshold/windows, scale-in window vars
└── outputs.tf                      # MODIFIED: new alarm/runbook names

infra/modules/app/                  # MODIFIED: enable detailed monitoring on launch template (1-min CPU metrics)

chaos/experiments.md                # MODIFIED: CPU experiment results through the saturation path
```

**Structure Decision**: Pure extension of the existing 003 layout — no new top-level directories or modules; the remediation module and Python package absorb the feature.

## Complexity Tracking

No constitutional violations — table intentionally empty.
