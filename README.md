# aiops-self-healing-aws

**An AWS-native AIOps lab: a FastAPI workload monitored on the four Golden Signals, stressed with hypothesis-driven chaos, and healed automatically through a guarded, auditable remediation pipeline — with AI-generated root-cause summaries delivered to Slack.**

Everything is defined as code, provisioned with a single `terraform apply`, and destroyed with a single `terraform destroy`.

## Architecture

The system has two distinct shapes, so it is documented as two diagrams: the **always-on platform** and the **event-driven incident pipeline** that wakes up when an alarm fires.

### 1. Platform & Observability (always-on)

Steady k6 traffic enters through the Internet Gateway to an ALB fronting an Auto Scaling Group running the FastAPI app (Docker Compose on EC2, systemd-managed). The ALB emits target-level metrics — the source of truth for error rates — and the app ships structured JSON logs and memory metrics to CloudWatch. Self-hosted Grafana dashboards the Golden Signals; DevOps Guru watches the tag-scoped stack for anomalies.

![Platform & Observability](docs/diagrams/01-platform-observability.png)

### 2. Guarded Self-Healing & AI Analysis (event-driven)

A chaos fault pushes a rate-based CloudWatch alarm into `ALARM`. One EventBridge rule fans out to **two parallel Lambdas**:

- **Remediation** — the decision brain. It checks the kill switch and cooldown, then climbs a per-class escalation ladder (error-rate: restart → scale-out → page; saturation: scale-out → page) by delegating to SSM Automation runbooks. Every attempt is audited to DynamoDB and narrated in Slack. After 15 minutes of sustained recovery it scales back in.
- **AI analysis** — a fail-open sidecar. It gathers bounded evidence (alarm details, ~50 error-log lines via Logs Insights, recent ASG activity), asks Amazon Nova Lite on Bedrock for a grounded root-cause JSON, and posts a follow-up `🧠 AI analysis` Slack message. It can never delay remediation: it runs in a separate invocation by construction.

![Guarded Self-Healing & AI Analysis Flow](docs/diagrams/02-self-healing-ai-analysis-flow.png)

Diagram source: [`docs/diagrams/generate_diagrams.py`](docs/diagrams/generate_diagrams.py) (Python [`diagrams`](https://diagrams.mingrammer.com/) library). Regenerate after any topology or alarm-flow change:

```bash
pip install -r docs/diagrams/requirements.txt   # needs graphviz `dot` on PATH
python docs/diagrams/generate_diagrams.py
```

## What This Project Demonstrates

The repository is built as a progressive reliability system, one feature per stage:

| Feature | What it adds |
|---|---|
| [001-baseline-golden-signals](specs/001-baseline-golden-signals/) | Load-balanced FastAPI app, Golden Signals dashboards, k6 load gen, DevOps Guru enablement |
| [002-chaos-experiment-suite](specs/002-chaos-experiment-suite/) | Deterministic, hypothesis-driven chaos experiments with stop-condition guardrails |
| [003-error-spike-remediation](specs/003-error-spike-remediation/) | Guarded self-healing for 5xx spikes: kill switch, cooldown, verification, audit, Slack |
| [004-tiered-escalation-remediation](specs/004-tiered-escalation-remediation/) | Per-class escalation ladders, CPU saturation alarm, human paging, guarded scale-in |
| [005-ai-incident-summaries](specs/005-ai-incident-summaries/) | Bedrock root-cause summaries in Slack + DevOps Guru insight evidence capture |

Governance and non-negotiable rules live in [`.specify/memory/constitution.md`](.specify/memory/constitution.md).

## A Self-Healing Incident, Step by Step

This is what a full validation run looks like, with the actual evidence captured along the way.

**1. Baseline.** The stack is up, k6 holds steady traffic, and the Golden Signals dashboard shows a healthy system:

![Golden Signals — steady load](docs/img/golden-signals-dashboard-steady-load-results.png)

**2. Fault injection.** A chaos endpoint raises the 5xx error rate, and the error signal moves immediately:

![Golden Signals — error spike](docs/img/golden-signals-dashboard-error-spike.png)

**3. Detection and remediation.** The rate-based alarm fires, and the remediation Lambda walks its ladder — restart first, scale-out if the fault persists:

![Remediation escalation — restart to scale-out](docs/img/remediation-escalation-restart-to-scale-out.png)

**4. AI root cause.** In parallel, the analysis Lambda posts a grounded summary citing real log evidence:

![Slack — AI analysis of the 5xx root cause](docs/img/slack-ai-analysis-5xx-root-cause.png)

**5. Human escalation when automation is exhausted.** If the ladder runs out (e.g. sustained CPU saturation), Slack gets a `<!channel>` page:

![Slack — escalated to human](docs/img/slack-escalated-to-human-automation-exhausted-cpu-high.png)

**6. Return to baseline.** After 15 minutes of verified recovery, the system scales itself back in:

![Slack — scaled in after recovery](docs/img/slack-scaled-in-to-baseline-after-recovery.png)

More evidence lives in [docs/img/](docs/img) (kill-switch behavior, loop-escalation, failed-remediation paths, k6 threshold results, EC2 views) and the DevOps Guru insight export in [docs/devops-guru-insight.md](docs/devops-guru-insight.md).

## Quickstart

```bash
cd infra
cp terraform.tfvars.example terraform.tfvars
# set grafana_admin_password, slack_webhook_url, bedrock_model_id
terraform init
terraform apply

export APP_URL="http://$(terraform output -raw alb_dns_name)"
export GRAFANA_URL="$(terraform output -raw grafana_url)"

curl -s "$APP_URL/health"
k6 run -e APP_URL="$APP_URL" ../loadgen/steady-traffic.js
```

Then open Grafana, inject chaos, and follow the relevant feature quickstart:

- [Baseline platform](specs/001-baseline-golden-signals/quickstart.md)
- [Chaos experiment suite](specs/002-chaos-experiment-suite/quickstart.md)
- [Error-spike self-healing](specs/003-error-spike-remediation/quickstart.md)
- [Tiered escalation and scale-in](specs/004-tiered-escalation-remediation/quickstart.md)
- [AI incident summaries](specs/005-ai-incident-summaries/quickstart.md)

### Operator commands

```bash
# Chaos injection
./scripts/chaos.sh errors 0.5     # 50% 5xx error rate
./scripts/chaos.sh latency 1500   # +1.5s latency
./scripts/chaos.sh cpu 120        # 120s CPU burn
./scripts/chaos.sh reset

# Kill switch (self-healing on/off)
aws ssm put-parameter --name /selfheal/enabled --value "false" --overwrite --region eu-west-1
aws ssm put-parameter --name /selfheal/enabled --value "true" --overwrite --region eu-west-1

# MTTR report from the incident audit table
./scripts/mttr-report.sh
```

## Repository Layout

| Path | Contents |
|---|---|
| `app/` | FastAPI workload, chaos endpoints, Dockerfile, pytest tests |
| `infra/` | Terraform root + modules (network, app, observability, grafana, devops-guru, remediation, chaos, analysis) |
| `remediation/` | Self-healing Lambda (decision brain), SSM runbooks, tests |
| `analysis/` | AI incident-analysis Lambda (Bedrock), tests |
| `chaos/` | Experiment definitions and runners |
| `loadgen/` | k6 traffic scripts |
| `scripts/` | Operator helpers (chaos, MTTR report) |
| `docs/` | Architecture diagrams, screenshots, DevOps Guru insight export |
| `specs/` | Feature specs, plans, quickstarts, contracts (spec-kit) |

## Tests and Quality Gates

```bash
# App tests
cd app && python -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/pytest

# Remediation tests
cd remediation && python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest tests/ -v

# Analysis tests
cd analysis && python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest tests/ -v

# IaC gates
cd infra && terraform fmt -check -recursive && terraform validate && terraform plan
```

## Conventions

- All AWS resources are defined in Terraform, version-pinned, project-tagged, and torn down with one `terraform destroy` — nothing is hand-created.
- Error metrics are **rates** via CloudWatch metric math, never raw counts; alarms use M-of-N evaluation.
- Chaos faults never affect `/health` or `/chaos/*` routes.
- Remediation is guarded (kill switch → cooldown → verify → audit → notify) and least-privilege; any wildcard IAM resource carries a justifying comment.
