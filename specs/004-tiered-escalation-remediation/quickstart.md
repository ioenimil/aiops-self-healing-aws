# Quickstart: Validating Tiered Escalation & CPU-Saturation Remediation

End-to-end validation scenarios for the deployed stack. References: [data-model.md](data-model.md), [contracts/](contracts/).

## Prerequisites

- 003 pipeline deployed and validated; `terraform -chdir=infra apply` run with this feature's changes.
- Kill switch enabled: `aws ssm get-parameter --name /selfheal/enabled` → `"true"`.
- ASG at baseline: desired 1, in-service 1. Both alarms `OK`. Slack channel visible.
- Unit tests green: `python -m pytest remediation/` · IaC clean: `terraform -chdir=infra fmt -check && terraform -chdir=infra validate`.

As-built names (rendered from `var.project`): alarms `<project>-target-5xx-rate` (error_rate) and `<project>-asg-cpu-high` (saturation); runbooks `<project>-restart-app` and `<project>-set-asg-capacity`; scale-in schedule rule `<project>-selfheal-scale-in-check` (rate 5 minutes, input `{"source":"selfheal.scale-in-check"}`). Note: the capacity runbook's wait step is implemented with `aws:executeScript` polling `DescribeAutoScalingGroups` (JSONPath in `aws:waitForAwsResourceProperty` cannot count in-service instances) — same observable contract: 480 s budget, execution `Failed` on timeout.

Useful watches (separate terminals):

```bash
watch -n 15 'aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names <asg> \
  --query "AutoScalingGroups[0].{Desired:DesiredCapacity,InService:length(Instances[?LifecycleState==\`InService\`])}"'
aws logs tail /aws/lambda/<project>-selfheal --follow
```

## Scenario 1 — Saturation → automatic scale-out (SC-001, SC-006)

1. Drive sustained CPU: `chaos/run-fis-experiment.sh cpu-stress` (PT5M stress-ng), or `/chaos/cpu` app fault via `chaos/run-app-experiment.sh`.
2. **Expect (~6 min)**: `<project>-asg-cpu-high` → ALARM (4-of-5 × 60 s at ≥80%); Lambda invoked; `set-asg-capacity` execution to desired 2; second instance in service; verification passes.
3. **Verify**: DynamoDB item with `failure_class=saturation`, `attempts[0].action=scale_out_runbook`, `status=resolved`, `outcome=auto_resolved`; green Slack message labelled `attempt 1/2: scale_out_runbook` with matching `incident_id`. Zero human actions.
4. **Flap check (SC-006)**: a short CPU burst (< 4 min) must produce no ALARM and no incident item.

## Scenario 2 — Error-rate ladder walks to human page (SC-002, SC-003)

1. Trigger the error spike (0.9 rate) and **re-apply the fault immediately after each remediation** so verification keeps failing (this is the forced-failure protocol from 003 quickstart, sustained).
2. **Expect**: rung 1 restart → verify fails → orange Slack `attempt 1/3: restart_runbook` with `Escalating to: scale_out_runbook`; continuation invocation → rung 2 scale-out → verify fails; rung 3 → red `<!channel>` page with the full attempts table, current capacity, and cooldown-expiry timestamp (the rung-2 failure is reported by the page itself — the terminal rung executes inline).
3. **Verify**: single DynamoDB item, `attempts` length 3, `status=escalated`, `outcome=escalated_paged`, `ladder_position=2`; all Slack messages share one `incident_id` (SC-004: reconstruct the timeline from Slack + the item alone).
4. Clear the fault. Confirm automation stays hands-off until cooldown expiry, then a fresh alarm (if re-triggered) opens a **new** incident.

## Scenario 3 — Automated scale-in after sustained recovery (SC-005)

1. From a scaled-out, healthy, incident-free state (end of Scenario 1), wait ≥ 15 min touching nothing.
2. **Expect (≤ 20 min)**: scheduled check fires; `set-asg-capacity` to desired 1; one instance drains; targets healthy.
3. **Verify**: item `alarm_target=scale-in#<asg>`, `outcome=scaled_in`; green Slack scale-in message; ASG desired/in-service = 1.
4. **Reset check**: repeat but trigger any incident during the 15-min window — scale-in must NOT run; clock resets.

## Scenario 4 — Guards on the new paths

1. **Kill switch**: set `/selfheal/enabled=false`, drive CPU saturation → no scale-out; audit item `disabled`; Slack suppression notice. Re-enable.
2. **Cooldown**: re-trigger saturation within 15 min of Scenario 1 → `loop_escalated`, no second scale-out.
3. **At-max**: trigger saturation while already at desired 2 → attempt `blocked`, ladder advances to page.
4. **Cap (FR-012)**: at no point during any scenario does in-service count exceed 2.

## Scenario 5 — Documentation (FR-014)

Update `chaos/experiments.md` results for `app-cpu` / `fis-cpu-stress` with the observed Scenario 1 run (hypothesis → observed detection/remediation → verdict) and add the Scenario 2 forced-failure observation.
