# Contract: Restart Runbook (SSM Automation Document)

**Source**: `remediation/runbooks/restart-app.yaml` (schemaVersion `0.3`, YAML, versioned in repo; uploaded by Terraform as `aws_ssm_document`, name `<project>-restart-app`)

## Purpose

Restart the demo app's Docker Compose systemd service (`demo-app.service`) on the given instances and verify the app answers its health check locally, then report success/failure to the calling Automation execution. The runbook is the *hands*; it makes no decisions (Principle II).

## Inputs

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `InstanceIds` | StringList | yes | In-service ASG instance IDs to restart, supplied by the Lambda |
| `AutomationAssumeRole` | String | yes | Role the Automation service assumes to run steps |
| `HealthTimeoutSeconds` | String | no (default `120`) | Per-instance budget for the local health check to pass |

## Steps

1. **`restartService`** (`aws:runCommand`, `AWS-RunShellScript` on `InstanceIds`):
   `sudo systemctl restart demo-app.service` — exits non-zero if systemd reports failure.
2. **`verifyHealth`** (`aws:runCommand`, `AWS-RunShellScript` on `InstanceIds`):
   retry loop polling `curl -fsS http://localhost:8000/health` every 5 s until success or `HealthTimeoutSeconds` elapses; exits non-zero on timeout, failing the step and thus the execution.

Both steps use the document's default failure behavior (abort ⇒ execution status `Failed`) so the Lambda observes a single terminal status.

## Outputs / observable contract

- `GetAutomationExecution` terminal status: `Success` (service restarted **and** locally healthy on every instance) or `Failed`/`TimedOut`/`Cancelled` (anything else).
- Per-step command output retained in SSM for post-incident inspection.

## Execution role (least privilege)

Dedicated `<project>-selfheal-automation` role, trusted by `ssm.amazonaws.com`, permitting:

- `ssm:SendCommand` on the `AWS-RunShellScript` document and on instances scoped by the project tag (condition `ssm:resourceTag/Project`)
- `ssm:GetCommandInvocation` / `ListCommandInvocations` / `ListCommands` (describe-only; wildcard requires justifying comment — `ListCommands` is required by `aws:runCommand`'s own completion-polling step, a distinct API from `ListCommandInvocations`)

## Preconditions (already satisfied by features 001/002)

- Instances run the SSM agent with an instance profile registered for Run Command (added for FIS in feature 002).
- `demo-app.service` exists on every app instance (`infra/modules/app/user_data.sh.tftpl`).
- `/health` is served on port 8000 and is never affected by chaos faults (project convention), so a passing check after restart means the restart genuinely cleared the fault state.
