<!--
Sync Impact Report
- Version change: 1.0.0 → 1.0.1
- Modified principles: V. Observability & Signal Quality — AI model wording
  changed from "Claude Haiku-class model" to "a small, cheap model —
  currently Amazon Nova Lite", reflecting the model actually deployed in
  feature 005 (eu.amazon.nova-lite-v1:0). Same change applied to the
  Technology Stack Constraints AI line. Vendor/wording correction, not a
  new requirement — PATCH bump.
- Added sections: none
- Removed sections: none
- Templates requiring updates:
  - .specify/templates/plan-template.md ✅ compatible (no hardcoded model name)
  - .specify/templates/spec-template.md ✅ compatible
  - .specify/templates/tasks-template.md ✅ compatible
  - .specify/templates/checklist-template.md ✅ compatible
  - specs/005-ai-incident-summaries/*.md ⚠ pending — spec.md, plan.md,
    research.md, tasks.md, quickstart.md, contracts/bedrock-prompt.md,
    checklists/requirements.md still say "Haiku"; update to Nova Lite.
  - CLAUDE.md ⚠ pending — Recent Changes entry for 005 pins Haiku model id.
- Follow-up TODOs: none
-->

# TechStream Self-Healing System Constitution

An AWS-native AIOps lab project that monitors a web application on the four
Golden Signals (latency, traffic, errors, saturation), automatically detects
incidents, and remediates them through a guarded, auditable pipeline.

## Core Principles

### I. Everything as Code

All infrastructure MUST be defined in Terraform. No resource may be created,
modified, or deleted by hand in the AWS console. The Terraform layout is
modular: thin wrapper modules over pinned community modules
(`terraform-aws-modules`) for commodity infrastructure (VPC, ASG, ALB), and
custom modules for the observability, remediation, chaos, and AI concerns.
All module and provider versions MUST be pinned. No Terragrunt; no
multi-account topology. Remediation runbooks are versioned SSM Automation
documents stored as YAML files in the repo, and chaos experiments are defined
as code — nothing operational lives outside version control.

**Rationale**: Reproducibility and auditability are the point of the lab; a
hand-created resource breaks both and makes `terraform destroy` unreliable.

### II. Guarded Remediation (NON-NEGOTIABLE)

Every automated remediation action MUST, in order:

1. Check the kill switch stored as an SSM Parameter before acting; if
   disabled, take no action and record why.
2. Enforce idempotency — never repeat the same remediation for the same
   target within the cooldown window; escalate to a human instead.
3. Verify recovery via health checks before closing the incident.
4. Write an audit record (what/when/why/outcome) to DynamoDB.
5. Notify Slack on both success and failure — automation is never silent.

Lambda is the decision brain; SSM Automation runbooks are the hands. Decision
logic MUST NOT execute remediation steps directly.

**Rationale**: Unguarded automation converts a single incident into a
self-inflicted outage loop; each gate removes a distinct failure mode.

### III. Hypothesis-Driven Chaos

Chaos experiments MUST be hypothesis-driven, defined as code in the repo, and
carry an explicit stop-condition guardrail. No random, unbounded fault
injection is permitted. Each experiment states the expected system behavior
(the hypothesis), the injected fault, the blast radius, and the abort
condition, and is documented in `experiments.md`.

**Rationale**: The purpose of chaos is to validate the self-healing pipeline
against a prediction, not to break things for their own sake.

### IV. Least-Privilege Security

IAM policies MUST follow least privilege, scoped to project tags. Wildcard
resource ARNs are prohibited except where the AWS service requires them, and
every such exception MUST carry a justifying comment. The kill switch,
cooldown state, and audit trail are security controls and MUST NOT be
bypassable by the remediation path itself.

**Rationale**: The remediation Lambda holds mutating permissions over
infrastructure; an over-scoped role turns a bug into a blast radius.

### V. Observability & Signal Quality

Monitoring is built on the four Golden Signals via CloudWatch. Alarms MUST
use rate-based metric math (not raw counts), M-of-N datapoint evaluation to
prevent flapping, and explicit missing-data treatment. The application MUST
emit structured JSON logs (required for log-based root-cause analysis).
Amazon DevOps Guru provides anomaly detection scoped to this stack's
resources only; Amazon Bedrock (a small, cheap model — currently Amazon
Nova Lite) generates incident root-cause summaries. Dashboards live on
self-hosted Grafana using the CloudWatch data source.

**Rationale**: The remediation pipeline is only as trustworthy as the signals
that trigger it; noisy or flapping alarms produce noisy, dangerous automation.

## Technology Stack Constraints

The following stack is non-negotiable for all features:

- **Infrastructure**: Terraform only, per Principle I.
- **Application**: Python FastAPI, containerized, run via Docker Compose on
  EC2, managed as a systemd unit so "restart the service" is a meaningful
  remediation action.
- **Cloud**: AWS only, single region (eu-west-1, Ireland). Metrics and
  alarms: CloudWatch. Dashboards: self-hosted Grafana on a dedicated EC2
  instance with the CloudWatch data source. Notifications: Slack incoming
  webhook.
- **AI**: Amazon DevOps Guru for anomaly detection; Amazon Bedrock (a small,
  cheap model — currently Amazon Nova Lite) for incident root-cause
  summaries.

## Cost Constraints

- Stay within or near the AWS free tier wherever possible: t3.micro
  instances; ASG desired=1, max=2.
- Every resource MUST be tagged with the project tag and destroyable with a
  single `terraform destroy`.
- DevOps Guru MUST be scoped to this stack's resources only (tag/stack
  boundary), never account-wide.

## Development Workflow & Quality Gates

- Lambda code is Python with type hints. Decision logic (kill switch,
  idempotency/cooldown, escalation) MUST have unit tests using mocked AWS
  clients before a feature is considered done.
- All documentation lives in the repo: README, remediation runbook docs,
  `experiments.md`, and an architecture diagram.
- Every feature ends demoable: a reviewer can trigger the scenario and
  observe detection, remediation, audit record, and Slack notification.
- Plans and specs MUST pass the Constitution Check gate against this
  document before implementation begins; violations require an entry in the
  plan's Complexity Tracking table with justification.

## Governance

This constitution supersedes all other practices in this repository. All PRs
and reviews MUST verify compliance with the principles above, in particular
the five remediation guards (Principle II), which are never waivable.

**Amendments**: Amendments are made by editing this file with a documented
rationale, a semantic version bump, and propagation of any impacts to the
templates under `.specify/templates/`. Versioning policy: MAJOR for
backward-incompatible principle removals or redefinitions; MINOR for new
principles or materially expanded guidance; PATCH for clarifications and
wording fixes.

**Compliance review**: The `/speckit-plan` Constitution Check gate is the
enforcement point at design time; code review is the enforcement point at
implementation time. Unjustifiable complexity or any bypass of the
remediation guards MUST block merge.

**Version**: 1.0.1 | **Ratified**: 2026-07-06 | **Last Amended**: 2026-07-10
