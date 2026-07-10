# Contract: FIS Experiments, Stop-Condition Alarm & Role (Terraform)

Feature `002-chaos-experiment-suite`. All resources live in
`infra/modules/chaos/`, wired into the single root `infra/main.tf`. No
hand-created resources; one `terraform apply`/`destroy` (FR-016, Principle I).

---

## Module inputs (`infra/modules/chaos/variables.tf`)

| Variable | Type | Default | Purpose |
|----------|------|---------|---------|
| `project` | string | — | naming + `Project` tag used for FIS target filters & role scoping |
| `region` | string | — | for SSM document ARN construction |
| `alb_arn_suffix` | string | — | CloudWatch `LoadBalancer` dimension (from `module.app`) |
| `target_group_arn_suffix` | string | — | CloudWatch `TargetGroup` dimension (from `module.app`) |
| `app_instance_role_name` | string | — | to attach `AmazonSSMManagedInstanceCore` (SSM RunCommand target) |
| `stop_5xx_ceiling_pct` | number | `30` | hard-ceiling 5xx rate that aborts any experiment (FR-010) |
| `cpu_stress_duration` | string | `"PT5M"` | ISO-8601 FIS action duration for CPU stress |
| `cpu_stress_workers` | number | `0` | stress-ng CPU workers (`0` = all cores) |

## Module outputs (`outputs.tf`) → surfaced at root (`infra/outputs.tf`)

- `fis_instance_termination_template_id`
- `fis_cpu_stress_template_id`
- `stop_condition_alarm_name`
- `fis_role_arn`

---

## R1 — Instance-termination template (`aws_fis_experiment_template`)

- **action**: `aws:ec2:terminate-instances`
- **target**: `resource_type = aws:ec2:instance`, `resource_tag { Project = var.project }`, `selection_mode = "COUNT(1)"` — exactly one random matching instance (FR-007).
- **stop_condition**: `{ source = "aws:cloudwatch:alarm", value = <alarm ARN> }` (R3).
- **role_arn**: FIS role (R4).
- **Expected outcome**: ASG (`health_check_type = "ELB"`, from app module) launches a replacement; ALB routes around the terminated target; no sustained 5xx (SC-002, Tier 0).

## R2 — CPU-stress template (`aws_fis_experiment_template`)

- **action**: `aws:ssm:send-command`, `documentArn` = `arn:aws:ssm:<region>::document/AWSFIS-Run-CPU-Stress`, `documentParameters = { DurationSeconds, CPU = var.cpu_stress_workers }`, action `duration = var.cpu_stress_duration`.
- **target**: `resource_type = aws:ec2:instance`, `resource_tag { Project = var.project }`, `selection_mode = "ALL"` (all matching, bounded to the tag) (FR-008/FR-009).
- **stop_condition**: same alarm (R3). **role_arn**: FIS role (R4).
- **Dependency**: `AmazonSSMManagedInstanceCore` attached to `app_instance_role_name` (see R5) — required for RunCommand to reach the instances.

## R3 — Stop-condition alarm (`aws_cloudwatch_metric_alarm`)

- Metric-math expression `e1 = 100*(elb5xx + tgt5xx)/req` over 60s periods (Principle V — rate, not raw counts):
  - `elb5xx`: `AWS/ApplicationELB` `HTTPCode_ELB_5XX_Count`, `LoadBalancer = var.alb_arn_suffix`, `Sum`
  - `tgt5xx`: `HTTPCode_Target_5XX_Count`, `LoadBalancer`+`TargetGroup`, `Sum`
  - `req`: `RequestCount`, `LoadBalancer`, `Sum`
- `threshold = var.stop_5xx_ceiling_pct`, `comparison_operator = GreaterThanThreshold`.
- `evaluation_periods = 3`, `datapoints_to_alarm = 2` (M-of-N anti-flap), `treat_missing_data = "notBreaching"`.
- Consumed by both templates as their `stop_condition` (FR-010, SC-004).

## R4 — FIS role (`aws_iam_role` + inline policy)

- **Trust**: `fis.amazonaws.com`.
- **Inline policy statements** (least privilege, FR-011 / Principle IV):
  - `ec2:TerminateInstances` — condition `aws:ResourceTag/Project = var.project`.
  - `ec2:DescribeInstances` — `Resource: "*"` **(justifying comment: EC2 Describe actions do not support resource-level permissions; required by FIS target resolution)**.
  - `ssm:SendCommand` — resources scoped to the `AWSFIS-Run-CPU-Stress` document ARN and `arn:aws:ec2:*:*:instance/*` with `aws:ResourceTag/Project` condition.
  - `ssm:GetCommandInvocation`, `ssm:ListCommands` — status reads **(comment where `*` needed)**.
  - `cloudwatch:DescribeAlarms` — `Resource:"*"` **(justifying comment: DescribeAlarms has no resource-level scoping; read-only, needed for stop condition)**.
- If FIS experiment logging to CloudWatch Logs is enabled: add `logs:CreateLogDelivery` / log-group writes scoped to a project log group (optional; comment any `*`).

## R5 — App instance-role attachment (in `infra/modules/app` or via chaos module)

- `aws_iam_role_policy_attachment` of `arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore` to `app_instance_role_name`.
- Justified in plan Complexity Tracking (SSM RunCommand registration precondition).

---

## Terraform gates (all must pass)

- `terraform fmt -check` clean.
- `terraform validate` passes with the chaos module wired.
- `terraform plan` shows: 2 FIS templates, 1 alarm, 1 role (+inline policy), 1 role-policy-attachment — all `Project`-tagged, and no changes that would break the feature-001 plan.
