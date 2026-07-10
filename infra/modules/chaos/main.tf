# Chaos experiment suite (feature 002): two FIS experiment templates guarded by
# a shared 5xx-rate stop-condition alarm, run under a dedicated least-privilege
# FIS role scoped to the Project tag. See contracts/fis-experiments.md.

data "aws_caller_identity" "current" {}

locals {
  cpu_stress_document_arn = "arn:aws:ssm:${var.region}::document/AWSFIS-Run-CPU-Stress"

  # FIS targets and IAM conditions match on Project AND this Name tag so only
  # ASG app instances are ever selectable — the Grafana host carries the same
  # Project tag and must stay outside the blast radius (FR-007).
  app_name_tag = "${var.project}-app"

  # The AWSFIS-Run-CPU-Stress document takes DurationSeconds while the FIS
  # action duration is ISO-8601; derive seconds from PT<n>M / PT<n>S so the
  # two stay in lockstep from a single variable.
  cpu_stress_seconds = (
    can(regex("^PT([0-9]+)M$", var.cpu_stress_duration))
    ? tonumber(regex("^PT([0-9]+)M$", var.cpu_stress_duration)[0]) * 60
    : tonumber(regex("^PT([0-9]+)S$", var.cpu_stress_duration)[0])
  )
}

########################################
# R4 — FIS least-privilege role
########################################

data "aws_iam_policy_document" "fis_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["fis.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fis" {
  name               = "${var.project}-fis"
  assume_role_policy = data.aws_iam_policy_document.fis_assume.json
}

data "aws_iam_policy_document" "fis" {
  # Terminate only instances carrying this project's tag (FR-011).
  statement {
    sid       = "TerminateProjectInstances"
    effect    = "Allow"
    actions   = ["ec2:TerminateInstances"]
    resources = ["arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.project]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Name"
      values   = [local.app_name_tag]
    }
  }

  statement {
    sid     = "DescribeInstancesForTargetResolution"
    effect  = "Allow"
    actions = ["ec2:DescribeInstances"]
    # EC2 Describe* actions do not support resource-level permissions; "*" is
    # required by FIS to resolve tag-matched targets. Read-only.
    resources = ["*"]
  }

  # SendCommand needs the document resource without a tag condition (SSM
  # documents don't carry the Project tag) — split from the instance statement.
  statement {
    sid       = "SendCpuStressDocument"
    effect    = "Allow"
    actions   = ["ssm:SendCommand"]
    resources = [local.cpu_stress_document_arn]
  }

  statement {
    sid       = "SendCommandToProjectInstances"
    effect    = "Allow"
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.project]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Name"
      values   = [local.app_name_tag]
    }
  }

  statement {
    sid    = "ReadCommandStatus"
    effect = "Allow"
    actions = [
      "ssm:GetCommandInvocation",
      "ssm:ListCommands",
      "ssm:CancelCommand",
    ]
    # These status/cancel reads have no resource-level scoping usable by FIS
    # (command ids are runtime-generated); "*" is required. Read/cancel only,
    # bounded in practice to commands FIS itself sent.
    resources = ["*"]
  }

  statement {
    sid     = "ReadStopConditionAlarm"
    effect  = "Allow"
    actions = ["cloudwatch:DescribeAlarms"]
    # DescribeAlarms has no resource-level scoping; read-only, needed by FIS
    # to evaluate the stop condition.
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "fis" {
  name   = "fis-chaos"
  role   = aws_iam_role.fis.id
  policy = data.aws_iam_policy_document.fis.json
}

########################################
# R5 — app instance role: SSM managed-instance registration
########################################

# AWS FIS aws:ssm:send-command can only reach instances registered with SSM.
# AmazonSSMManagedInstanceCore is AWS's documented way to register them; a
# hand-written minimal policy would still need the same Resource:"*" channel
# actions (ssm:UpdateInstanceInformation, ssmmessages:*, ec2messages:*), so it
# offers no real scope reduction while risking registration failures. The
# attachment is tag-bounded in effect: only project instances carry this role.
# (Justified in plan.md Complexity Tracking.)
resource "aws_iam_role_policy_attachment" "app_ssm_core" {
  role       = var.app_instance_role_name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

########################################
# R3 — shared stop-condition alarm (5xx rate hard ceiling)
########################################

# Rate via metric math, never raw counts (Principle V). Same rate definition
# as the Grafana error-rate panel; M-of-N + notBreaching per constitution.
resource "aws_cloudwatch_metric_alarm" "stop_5xx_rate" {
  alarm_name          = "${var.project}-chaos-stop-5xx-rate"
  alarm_description   = "Chaos stop condition: aborts any running FIS experiment when the ALB 5xx rate exceeds ${var.stop_5xx_ceiling_pct}% (FR-010)."
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.stop_5xx_ceiling_pct
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "e1"
    expression  = "100*(elb5xx+tgt5xx)/req"
    label       = "ALB 5xx rate (%)"
    return_data = true
  }

  metric_query {
    id = "elb5xx"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_ELB_5XX_Count"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = var.alb_arn_suffix
      }
    }
  }

  metric_query {
    id = "tgt5xx"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_Target_5XX_Count"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = var.alb_arn_suffix
        TargetGroup  = var.target_group_arn_suffix
      }
    }
  }

  metric_query {
    id = "req"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "RequestCount"
      period      = 60
      stat        = "Sum"
      dimensions = {
        LoadBalancer = var.alb_arn_suffix
      }
    }
  }
}

########################################
# R1 — instance-termination experiment template
########################################

resource "aws_fis_experiment_template" "instance_termination" {
  description = "Terminate exactly one ${var.project} instance to prove Tier 0 self-healing (ASG replacement + ALB routing)."
  role_arn    = aws_iam_role.fis.arn

  stop_condition {
    source = "aws:cloudwatch:alarm"
    value  = aws_cloudwatch_metric_alarm.stop_5xx_rate.arn
  }

  target {
    name           = "app-instances"
    resource_type  = "aws:ec2:instance"
    selection_mode = "COUNT(1)" # exactly one random matching instance (FR-007)

    resource_tag {
      key   = "Project"
      value = var.project
    }

    resource_tag {
      key   = "Name"
      value = local.app_name_tag
    }
  }

  action {
    name      = "terminate-one-instance"
    action_id = "aws:ec2:terminate-instances"

    target {
      key   = "Instances"
      value = "app-instances"
    }
  }
}

########################################
# R2 — CPU-stress experiment template (SSM RunCommand)
########################################

resource "aws_fis_experiment_template" "cpu_stress" {
  description = "Run AWSFIS-Run-CPU-Stress on all ${var.project} instances to drive the saturation signal, bounded by the 5xx stop condition."
  role_arn    = aws_iam_role.fis.arn

  stop_condition {
    source = "aws:cloudwatch:alarm"
    value  = aws_cloudwatch_metric_alarm.stop_5xx_rate.arn
  }

  target {
    name           = "app-instances"
    resource_type  = "aws:ec2:instance"
    selection_mode = "ALL" # all tag-matched instances, bounded to the tag (FR-009)

    resource_tag {
      key   = "Project"
      value = var.project
    }

    resource_tag {
      key   = "Name"
      value = local.app_name_tag
    }
  }

  action {
    name      = "cpu-stress"
    action_id = "aws:ssm:send-command"

    parameter {
      key   = "documentArn"
      value = local.cpu_stress_document_arn
    }

    parameter {
      key = "documentParameters"
      value = jsonencode({
        DurationSeconds = tostring(local.cpu_stress_seconds)
        CPU             = tostring(var.cpu_stress_workers)
      })
    }

    parameter {
      key   = "duration"
      value = var.cpu_stress_duration
    }

    target {
      key   = "Instances"
      value = "app-instances"
    }
  }

  depends_on = [aws_iam_role_policy_attachment.app_ssm_core]
}
