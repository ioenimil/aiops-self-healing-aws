# Implementation Plan: Baseline Platform with Golden Signal Observability

**Branch**: `001-baseline-golden-signals` | **Date**: 2026-07-06 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/001-baseline-golden-signals/spec.md`

## Summary

Stand up the foundation of the self-healing lab: a FastAPI demo app (with chaos-injection endpoints and structured JSON logging) running in an ASG (desired 1, max 2) behind an ALB in eu-west-1, fully defined in Terraform using pinned `terraform-aws-modules` wrappers plus custom modules for observability. Memory metrics come from the CloudWatch Agent; a dedicated Grafana EC2 instance is provisioned with the CloudWatch data source and a Golden Signals dashboard as code; a k6 script generates steady traffic; Amazon DevOps Guru is enabled tag-scoped to this stack from day one.

## Technical Context

**Language/Version**: Python 3.12 (app), Terraform ≥ 1.9 with pinned AWS provider `~> 5.x`

**Primary Dependencies**: FastAPI + Uvicorn (app, containerized via Docker Compose, managed by systemd); `terraform-aws-modules/vpc`, `/alb`, `/autoscaling` (pinned); Grafana OSS (dedicated EC2, file-based provisioning); CloudWatch Agent; k6 (load generation); Amazon DevOps Guru

**Storage**: None (chaos state is in-memory per instance; logs go to a CloudWatch log group)

**Testing**: `terraform validate` + `terraform plan` as IaC gates; pytest for the FastAPI app (endpoint behavior, chaos-state validation); manual/scripted end-to-end validation via quickstart.md

**Target Platform**: AWS eu-west-1, t3.micro EC2 (Amazon Linux 2023), single region, free-tier-leaning

**Project Type**: Infrastructure-as-code stack + small containerized web service

**Performance Goals**: Modest lab traffic (~5–20 req/s from k6) — enough to populate all four Golden Signals; dashboard shows live data within 5 minutes of traffic start

**Constraints**: Single `terraform apply`/`destroy` from zero; everything tagged with the project tag; no manual console steps; DevOps Guru scoped to stack resources only; ALB target-level metrics are the source of truth for latency/traffic/errors

**Scale/Scope**: ASG desired 1 / max 2; one Grafana instance; one VPC; no alerting or remediation in this feature

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | Notes |
|-----------|--------|-------|
| I. Everything as Code | PASS | All resources in Terraform; pinned community modules for VPC/ALB/ASG, custom modules for observability/Grafana/DevOps Guru; Grafana dashboard + data source provisioned from files in the repo; no console steps. |
| II. Guarded Remediation | N/A (PASS) | No remediation in this feature. Nothing here (chaos endpoints, dashboards) executes automated actions. |
| III. Hypothesis-Driven Chaos | PASS | This feature builds chaos *endpoints* (controllable, parameter-validated, resettable), not experiments. Fault injection is operator-triggered and bounded; formal experiments.md entries come with later features that use them. |
| IV. Least-Privilege Security | PASS | Instance roles scoped: app instances get CloudWatch logs/metrics put permissions only; Grafana instance gets read-only CloudWatch/logs/EC2-describe permissions (some CloudWatch read actions require `*` resource — will carry justifying comments). |
| V. Observability & Signal Quality | PASS | Four Golden Signals from ALB target-level metrics + CW Agent; error rate via metric math (rate, not raw count); structured JSON logs to a log group; Grafana on dedicated EC2 with CloudWatch data source; DevOps Guru tag-scoped. No alarms yet (later feature), so M-of-N rules don't apply here. |
| Tech stack constraints | PASS | FastAPI + Docker Compose + systemd on EC2; eu-west-1; t3.micro; ASG 1/2; CloudWatch + self-hosted Grafana. |
| Cost constraints | PASS | t3.micro everywhere; single NAT avoided (public subnets for lab); everything project-tagged and destroyable in one command; DevOps Guru tag-scoped. |

**Post-Phase-1 re-check**: PASS — design artifacts introduce no new violations. Complexity Tracking left empty.

## Project Structure

### Documentation (this feature)

```text
specs/001-baseline-golden-signals/
├── plan.md              # This file
├── research.md          # Phase 0 output
├── data-model.md        # Phase 1 output
├── quickstart.md        # Phase 1 output
├── contracts/           # Phase 1 output
│   ├── app-api.md       # FastAPI endpoint contract (/, /health, /chaos/*)
│   └── observability.md # Metrics, log schema, dashboard panel contract
└── tasks.md             # Phase 2 output (/speckit-tasks — NOT created by /speckit-plan)
```

### Source Code (repository root)

```text
app/
├── main.py                  # FastAPI app: /, /health, /chaos/*
├── chaos.py                 # In-memory ChaosState + fault logic
├── logging_config.py        # Structured JSON log formatter
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
└── tests/
    ├── test_endpoints.py
    └── test_chaos.py

infra/
├── main.tf                  # Root module wiring
├── variables.tf
├── outputs.tf               # ALB DNS, Grafana URL, log group name
├── versions.tf              # Pinned provider + module versions
├── terraform.tfvars.example
└── modules/
    ├── network/             # Thin wrapper over terraform-aws-modules/vpc
    ├── app/                 # Wrapper over ALB + ASG modules, launch template,
    │                        #   user-data (Docker Compose, systemd, CW Agent), IAM
    ├── observability/       # Log group, CW Agent config (SSM parameter)
    ├── grafana/             # Grafana EC2, IAM (read-only), user-data provisioning
    │   └── files/           # datasource.yml, dashboard-provider.yml, golden-signals.json
    └── devops-guru/         # DevOps Guru resource collection (tag-scoped)

loadgen/
└── steady-traffic.js        # k6 script: steady GET / traffic

scripts/
└── chaos.sh                 # Convenience curl wrappers for /chaos/* (optional)
```

**Structure Decision**: Three top-level concerns — `app/` (the FastAPI service, self-contained with its own tests and container build), `infra/` (single Terraform root with five modules: thin wrappers over community modules for commodity infra per Principle I, custom modules for observability/Grafana/DevOps Guru), and `loadgen/` (k6 script run from the operator's machine). This mirrors the constitution's modular-Terraform mandate and keeps `terraform apply` a single entry point.

## Complexity Tracking

No constitution violations — table intentionally empty.
