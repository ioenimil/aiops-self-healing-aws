# Quickstart: Validating Error-Spike Self-Healing

**Feature**: 003-error-spike-remediation

## Prerequisites

- Features 001/002 deployed (ALB+ASG app, chaos endpoints, `chaos/run-app-experiment.sh`).
- `slack_webhook_url` set in `infra/terraform.tfvars` (sensitive — never commit) and a Slack channel receiving the webhook.
- Stack applied: `cd infra && terraform init && terraform apply`.
- Kill switch enabled (default): `aws ssm get-parameter --name /selfheal/enabled --region eu-west-1` → `"true"`.

## Static gates

```bash
cd infra && terraform fmt -check -recursive && terraform validate && terraform plan
cd ../remediation && python -m pytest tests/ -v   # all decision-branch tests pass (SC-006)
```

## Scenario 1 — End-to-end auto-remediation (User Story 1, SC-001/SC-002)

1. Start background load (keeps RequestCount non-zero): `k6 run loadgen/<steady-script>.js`.
2. Inject the error spike (reuse feature 002 experiment): `chaos/run-app-experiment.sh` error-spike variant (sets app error rate above 5% via `/chaos/*`).
3. **Expect, in order (~10 min total)**:
   - ≤ ~3 min after breach: alarm `<project>-target-5xx-rate` → `ALARM` (CloudWatch console / Grafana).
   - Lambda log group shows the decision flow; SSM Automation execution `<project>-restart-app` runs and succeeds.
   - App restarts ⇒ chaos state cleared ⇒ error rate back below 5%.
   - Slack: ✅ auto-resolved message with full timeline and MTTR.
   - Audit record: `aws dynamodb query --table-name <project>-selfheal-incidents ...` → item with `detected_at`, `action=restart_runbook`, `remediated_at`, `verified=true`, `outcome=auto_resolved` ([data-model.md](data-model.md)).

## Scenario 2 — Kill switch (User Story 2, SC-003)

1. `aws ssm put-parameter --name /selfheal/enabled --value "false" --overwrite --region eu-west-1`
2. Re-inject the error spike (after the alarm has returned to OK).
3. **Expect**: alarm fires; **no** Automation execution; Slack ⏸️ "self-healing disabled" notice; audit record with `outcome=disabled`.
4. Re-enable: `aws ssm put-parameter --name /selfheal/enabled --value "true" --overwrite --region eu-west-1`.

## Scenario 3 — Cooldown / loop escalation (User Story 3, SC-004)

1. Run Scenario 1 to completion (an auto-resolved remediation exists, < 15 min old).
2. Immediately re-inject the same error spike so the alarm fires again within the window.
3. **Expect**: **no** second Automation execution; Slack 🔁 "remediation loop suspected" escalation; audit record with `outcome=loop_escalated`.
4. After 15+ min, a re-trigger remediates normally again.

## Scenario 4 — Audit / MTTR review (User Story 4, SC-005)

Scan the incidents table after Scenarios 1–3: every incident has a complete lifecycle record; for `auto_resolved` items compute `remediated_at − detected_at` = MTTR with no other data source.

## Cleanup

Stop k6; reset chaos state (`POST /chaos/reset` via the ALB or let restarts clear it); confirm alarm returns to OK. Full teardown: `cd infra && terraform destroy`.
