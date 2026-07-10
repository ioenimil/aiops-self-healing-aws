# Contract: `set-asg-capacity` SSM Automation runbook

**Source**: `remediation/runbooks/set-asg-capacity.yaml` (schemaVersion 0.3), uploaded by Terraform as `<project>-set-asg-capacity`.

## Inputs

| Input | Type | Constraint |
|-------|------|-----------|
| `AsgName` | String | required |
| `DesiredCapacity` | String | `"1"` or `"2"` only (allowedValues) — hard cap in the document itself |
| `AutomationAssumeRole` | String | the remediation automation role ARN |

## Steps

1. `aws:executeScript` — `autoscaling.set_desired_capacity` with `HonorCooldown=False` (the Lambda owns cooldown semantics, not the ASG). Implemented as a script (not `aws:executeAwsApi`) because `aws:executeAwsApi` substitutes document parameters as JSON strings, and `SetDesiredCapacity` requires an int `DesiredCapacity` — the script casts explicitly.
2. `aws:executeScript` — poll `DescribeAutoScalingGroups` until the count of instances with `LifecycleState = InService` equals `DesiredCapacity`; timeout 480 s ⇒ step failure ⇒ execution `Failed`. (Not `aws:waitForAwsResourceProperty`: its JSONPath can't count in-service instances.)

## Outputs / observability

- Terminal statuses consumed by the Lambda: `Success`, `Failed`, `TimedOut`, `Cancelled` (same polling contract as `restart-app`).
- The runbook mutates only the named ASG; it performs no health verification beyond in-service count — ALB-level recovery verification is the Lambda's Guard 4, by design (brain verifies, hands execute).

## IAM (automation role additions)

- `autoscaling:SetDesiredCapacity` scoped to the ASG ARN.
- `autoscaling:DescribeAutoScalingGroups` on `Resource: "*"` — AWS does not support resource-level permissions for Describe calls (justifying comment required in Terraform, Principle IV).
