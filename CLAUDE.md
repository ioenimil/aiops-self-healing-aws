# aiops-self-healing-aws

AWS-native AIOps lab: a demo web app monitored on the four Golden Signals with automated, guarded self-healing. Governed by `.specify/memory/constitution.md` (read it before planning or reviewing anything).

## Active Technologies

- **IaC**: Terraform ≥ 1.9, AWS provider `~> 5.x`, pinned `terraform-aws-modules` (vpc/alb/autoscaling) wrapped by thin modules in `infra/modules/`; custom modules for observability, Grafana, DevOps Guru. Single root in `infra/`, single region `eu-west-1`, everything project-tagged, one apply/destroy.
- **App**: Python 3.12 FastAPI + Uvicorn, Docker Compose on EC2 (AL2023, t3.micro), managed as a systemd unit. Chaos-injection endpoints with in-memory per-instance state. Structured JSON logs → CloudWatch log group via Docker `awslogs` driver.
- **Observability**: CloudWatch (ALB target-level metrics = source of truth; CW Agent for memory %), self-hosted Grafana OSS on dedicated EC2 with file-provisioned CloudWatch data source + dashboards, Amazon DevOps Guru tag-scoped (`devops-guru-<project>` tag key).
- **Load gen**: k6 (`loadgen/`), run from the operator machine.
- **Tests**: pytest (app), `terraform fmt -check` / `validate` / `plan` (IaC).

## Project Structure

- `app/` — FastAPI service, Dockerfile, docker-compose.yml, pytest tests
- `infra/` — Terraform root + `modules/{network,app,observability,grafana,devops-guru}`
- `loadgen/` — k6 scripts
- `remediation/` — self-healing Lambda (decision brain), SSM Automation runbooks (`runbooks/*.yaml`), pytest tests
- `analysis/` — AI incident-analysis Lambda (Bedrock root-cause summaries), pytest tests (feature 005)
- `docs/` — evidence artifacts (DevOps Guru insight exports, screenshots)
- `specs/<NNN-feature>/` — spec-kit artifacts (spec, plan, research, contracts, tasks)

## Conventions

- No hand-created AWS resources, ever; all versions pinned.
- Error metrics as rates via metric math, never raw counts.
- Chaos faults never affect `/health` or `/chaos/*` routes.
- IAM least-privilege; any `Resource: "*"` requires a justifying comment.

## Recent Changes

- 005-ai-incident-summaries: dedicated analysis Lambda (`analysis/`, parallel EventBridge target on the alarm rule — remediation path untouched for structural fail-open) gathering alarm + ~50 error-log lines (Logs Insights) + ASG activities, Amazon Bedrock Amazon Nova Lite via Converse API for grounded root-cause JSON, follow-up Slack `🧠 AI analysis` message, `ai_analysis` map on the incident audit record, `/selfheal/analysis-enabled` switch; DevOps Guru insight export into `docs/` — implemented (model pinned: `eu.amazon.nova-lite-v1:0`; constitution v1.0.1 amended to allow any small/cheap Bedrock model rather than Haiku-class specifically); awaiting `terraform apply` + deployed E2E validation (quickstart Scenarios 1–4, 6) and console screenshots into `docs/img/`.
- 004-tiered-escalation-remediation: per-class escalation ladders (error-rate: restart → scale-out → Slack `<!channel>` page; saturation: scale-out → page), CPU ≥80%/5-min M-of-N alarm, parameterized `set-asg-capacity` runbook, one-rung-per-Lambda-invocation continuation chaining, `attempts[]` on the incident record, scheduled guarded scale-in after 15 min recovery — planned.
- 003-error-spike-remediation: guarded self-healing (5xx-rate alarm → EventBridge → Python 3.12 Lambda with kill switch `/selfheal/enabled`, DynamoDB cooldown/audit table, SSM Automation restart runbook, Slack webhook notifications) — implemented; awaiting deployed E2E validation (quickstart Scenarios 1–4).
- 001-baseline-golden-signals: baseline platform (ALB+ASG FastAPI app, chaos endpoints, Grafana Golden Signals dashboard, k6, DevOps Guru enablement) — planned.
