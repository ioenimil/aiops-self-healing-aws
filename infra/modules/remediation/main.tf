# Guarded self-healing pipeline (feature 003): 5xx-rate alarm → EventBridge →
# remediation Lambda (decision brain) → SSM Automation restart runbook, with
# kill switch, DynamoDB cooldown/audit table, and Slack notifications.
# Guard order is constitutional (Principle II); the Lambda enforces it —
# nothing here remediates directly.

data "aws_caller_identity" "current" {}

locals {
  lambda_name           = "${var.project}-selfheal"
  runbook_name          = "${var.project}-restart-app"
  capacity_runbook_name = "${var.project}-set-asg-capacity"
  table_name            = "${var.project}-selfheal-incidents"
  alarm_name            = "${var.project}-target-5xx-rate"
  cpu_alarm_name        = "${var.project}-asg-cpu-high"

  # Constructed (not referenced) to break the role-policy → function → role
  # dependency cycle for the ladder's async self-invocation.
  lambda_arn = "arn:aws:lambda:${var.region}:${data.aws_caller_identity.current.account_id}:function:${local.lambda_name}"

  # ASG ARNs carry a runtime-generated UUID segment; wildcard only that
  # segment while pinning the group name (least privilege, research 004 R9).
  asg_arn_pattern = "arn:aws:autoscaling:${var.region}:${data.aws_caller_identity.current.account_id}:autoScalingGroup:*:autoScalingGroupName/${var.asg_name}"

  # Alarm → failure-class routing rendered into the Lambda env (research 004
  # R4): Terraform owns both alarm names and the env, so they cannot drift.
  alarm_class_map = {
    (local.alarm_name)     = "error_rate"
    (local.cpu_alarm_name) = "saturation"
  }
}

########################################
# Audit + cooldown table (research.md R4, data-model.md)
########################################

resource "aws_dynamodb_table" "incidents" {
  name         = local.table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "alarm_target"
  range_key    = "detected_at"

  attribute {
    name = "alarm_target"
    type = "S"
  }

  attribute {
    name = "detected_at"
    type = "S"
  }

  ttl {
    attribute_name = "ttl"
    enabled        = true
  }
}

########################################
# Kill switch (research.md R3)
########################################

resource "aws_ssm_parameter" "kill_switch" {
  name        = var.kill_switch_name
  description = "Self-healing kill switch: anything other than \"true\" disables all remediation (fail-safe)."
  type        = "String"
  value       = "true"

  # Operators flip this with `aws ssm put-parameter` at runtime; Terraform
  # must never revert an operational disable on the next apply.
  lifecycle {
    ignore_changes = [value]
  }
}

########################################
# Detection alarm (research.md R1): target 5xx RATE via metric math,
# 3-of-5 one-minute datapoints, missing data not breaching (Principle V).
########################################

resource "aws_cloudwatch_metric_alarm" "target_5xx_rate" {
  alarm_name          = local.alarm_name
  alarm_description   = "Self-healing trigger: ALB target 5xx rate above ${var.error_rate_threshold_pct}% (3 of 5 one-minute datapoints)."
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.error_rate_threshold_pct
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "e1"
    expression  = "100*tgt5xx/req"
    label       = "Target 5xx rate (%)"
    return_data = true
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
        TargetGroup  = var.target_group_arn_suffix
      }
    }
  }
}

########################################
# CPU saturation alarm (004 research R1): fleet-average CPU ≥ threshold for
# 4 of 5 one-minute datapoints (M-of-N, Principle V). Detailed monitoring on
# the launch template provides the 1-minute datapoints.
########################################

resource "aws_cloudwatch_metric_alarm" "asg_cpu_high" {
  alarm_name          = local.cpu_alarm_name
  alarm_description   = "Self-healing trigger: ASG fleet-average CPU at or above ${var.cpu_threshold_pct}% (4 of 5 one-minute datapoints)."
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = var.cpu_threshold_pct
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 4
  treat_missing_data  = "notBreaching"

  dimensions = {
    AutoScalingGroupName = var.asg_name
  }
}

########################################
# Restart runbook (contracts/runbook-restart-app.md) — YAML in repo is the
# source of truth (Principle I), uploaded here.
########################################

resource "aws_ssm_document" "restart_app" {
  name            = local.runbook_name
  document_type   = "Automation"
  document_format = "YAML"
  content         = file("${var.lambda_source_dir}/runbooks/restart-app.yaml")
}

# Capacity runbook (contracts/runbook-set-asg-capacity.md): one parameterized
# document for scale-out (2) and scale-in (1); DesiredCapacity is hard-capped
# by allowedValues in the document itself.
resource "aws_ssm_document" "set_asg_capacity" {
  name            = local.capacity_runbook_name
  document_type   = "Automation"
  document_format = "YAML"
  content         = file("${var.lambda_source_dir}/runbooks/set-asg-capacity.yaml")
}

# Role the Automation service assumes to run the runbook steps.
data "aws_iam_policy_document" "automation_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ssm.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "automation" {
  name               = "${var.project}-selfheal-automation"
  assume_role_policy = data.aws_iam_policy_document.automation_assume.json
}

data "aws_iam_policy_document" "automation" {
  # SendCommand needs the document resource without a tag condition (the AWS
  # managed document carries no project tag) — split from the instances.
  statement {
    sid       = "SendShellScriptDocument"
    effect    = "Allow"
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ssm:${var.region}::document/AWS-RunShellScript"]
  }

  statement {
    sid       = "SendCommandToProjectInstances"
    effect    = "Allow"
    actions   = ["ssm:SendCommand"]
    resources = ["arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "ssm:resourceTag/Project"
      values   = [var.project]
    }
  }

  statement {
    sid    = "ReadCommandStatus"
    effect = "Allow"
    actions = [
      "ssm:GetCommandInvocation",
      "ssm:ListCommandInvocations",
      # aws:runCommand's own completion-polling step calls ListCommands (a
      # distinct API from ListCommandInvocations) to check terminal status.
      "ssm:ListCommands",
      # aws:runCommand verifies SSM-agent availability on the targets before
      # sending the command; DescribeInstanceInformation is that check.
      "ssm:DescribeInstanceInformation",
    ]
    # Command invocation reads have no resource-level scoping (command IDs
    # are runtime-generated); "*" is required. Describe-only.
    resources = ["*"]
  }

  statement {
    sid       = "SetAsgCapacity"
    effect    = "Allow"
    actions   = ["autoscaling:SetDesiredCapacity"]
    resources = [local.asg_arn_pattern]
  }

  statement {
    sid     = "WaitForInServiceCount"
    effect  = "Allow"
    actions = ["autoscaling:DescribeAutoScalingGroups"]
    # Describe-only; the autoscaling Describe* APIs do not support
    # resource-level permissions (AWS limitation), so "*" is required
    # (research 004 R9).
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "automation" {
  name   = "selfheal-runbook"
  role   = aws_iam_role.automation.id
  policy = data.aws_iam_policy_document.automation.json
}

########################################
# Remediation Lambda — the decision brain
########################################

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.lambda_name}"
  retention_in_days = 7
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${local.lambda_name}-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

# Least-privilege table from contracts/lambda-decision-flow.md.
data "aws_iam_policy_document" "lambda" {
  statement {
    sid       = "ReadKillSwitch"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.kill_switch.arn]
  }

  statement {
    sid    = "IncidentAuditTable"
    effect = "Allow"
    actions = [
      "dynamodb:Query",
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
    ]
    resources = [aws_dynamodb_table.incidents.arn]
  }

  statement {
    sid     = "StartRunbooks"
    effect  = "Allow"
    actions = ["ssm:StartAutomationExecution"]
    resources = [
      "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:automation-definition/${aws_ssm_document.restart_app.name}:*",
      "arn:aws:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:automation-definition/${aws_ssm_document.set_asg_capacity.name}:*",
    ]
  }

  statement {
    sid     = "ContinueOwnLadder"
    effect  = "Allow"
    actions = ["lambda:InvokeFunction"]
    # Self-invocation only (ladder continuation, research 004 R3/R9).
    resources = [local.lambda_arn]
  }

  statement {
    sid     = "ScaleInHealthGate"
    effect  = "Allow"
    actions = ["cloudwatch:DescribeAlarms"]
    resources = [
      aws_cloudwatch_metric_alarm.target_5xx_rate.arn,
      aws_cloudwatch_metric_alarm.asg_cpu_high.arn,
    ]
  }

  statement {
    sid     = "ReadAutomationStatus"
    effect  = "Allow"
    actions = ["ssm:GetAutomationExecution"]
    # GetAutomationExecution does not support resource-level scoping
    # (execution IDs are runtime-generated); "*" is required. Read-only.
    resources = ["*"]
  }

  statement {
    sid       = "PassAutomationRole"
    effect    = "Allow"
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.automation.arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ssm.amazonaws.com"]
    }
  }

  statement {
    sid     = "ResolveRestartTargets"
    effect  = "Allow"
    actions = ["autoscaling:DescribeAutoScalingGroups"]
    # Describe-only; the autoscaling Describe* APIs do not support
    # resource-level permissions, so "*" is required.
    resources = ["*"]
  }

  statement {
    sid     = "VerifyTargetHealth"
    effect  = "Allow"
    actions = ["elasticloadbalancing:DescribeTargetHealth"]
    # Describe-only; ELBv2 Describe* APIs do not support resource-level
    # permissions, so "*" is required.
    resources = ["*"]
  }

  statement {
    sid    = "WriteOwnLogs"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["${aws_cloudwatch_log_group.lambda.arn}:*"]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "selfheal-decision"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# Package only the runtime sources, laid out as a `remediation` package so
# imports match local pytest runs. boto3 is bundled in the runtime; Slack
# uses stdlib urllib — no third-party packaging (plan.md).
data "archive_file" "lambda" {
  type        = "zip"
  output_path = "${path.root}/.terraform/${local.lambda_name}.zip"

  source {
    content  = file("${var.lambda_source_dir}/__init__.py")
    filename = "remediation/__init__.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/handler.py")
    filename = "remediation/handler.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/decision.py")
    filename = "remediation/decision.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/aws.py")
    filename = "remediation/aws.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/slack.py")
    filename = "remediation/slack.py"
  }
}

resource "aws_lambda_function" "selfheal" {
  function_name    = local.lambda_name
  description      = "Self-healing decision brain: enforces kill switch → cooldown → runbook → verify → audit+notify."
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  handler          = "remediation.handler.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  # One ladder rung per invocation (research 004 R3): worst case is the
  # scale-out rung — capacity runbook (480 s incl. instance boot) plus
  # verification polling (300 s) plus overhead — so the Lambda maximum.
  timeout     = 900
  memory_size = 128

  environment {
    variables = {
      KILL_SWITCH_PARAM         = aws_ssm_parameter.kill_switch.name
      INCIDENTS_TABLE           = aws_dynamodb_table.incidents.name
      RUNBOOK_NAME              = aws_ssm_document.restart_app.name
      CAPACITY_RUNBOOK_NAME     = aws_ssm_document.set_asg_capacity.name
      AUTOMATION_ROLE_ARN       = aws_iam_role.automation.arn
      ASG_NAME                  = var.asg_name
      TARGET_GROUP_ARN          = var.target_group_arn
      SLACK_WEBHOOK_URL         = var.slack_webhook_url
      COOLDOWN_SECONDS          = tostring(var.cooldown_seconds)
      VERIFY_TIMEOUT_SECONDS    = tostring(var.verify_timeout_seconds)
      ALARM_CLASS_MAP           = jsonencode(local.alarm_class_map)
      LAMBDA_ARN                = local.lambda_arn
      SCALE_IN_RECOVERY_SECONDS = tostring(var.scale_in_recovery_seconds)
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
}

########################################
# Trigger: alarm state change → EventBridge → Lambda (research.md R2)
########################################

resource "aws_cloudwatch_event_rule" "alarm_to_lambda" {
  name        = "${local.lambda_name}-trigger"
  description = "Routes the detection alarms' transitions into ALARM to the remediation Lambda."

  event_pattern = jsonencode({
    source      = ["aws.cloudwatch"]
    detail-type = ["CloudWatch Alarm State Change"]
    detail = {
      alarmName = [
        aws_cloudwatch_metric_alarm.target_5xx_rate.alarm_name,
        aws_cloudwatch_metric_alarm.asg_cpu_high.alarm_name,
      ]
      state = {
        value = ["ALARM"]
      }
    }
  })
}

resource "aws_cloudwatch_event_target" "lambda" {
  rule = aws_cloudwatch_event_rule.alarm_to_lambda.name
  arn  = aws_lambda_function.selfheal.arn
}

resource "aws_lambda_permission" "eventbridge" {
  statement_id  = "AllowEventBridgeInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.selfheal.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.alarm_to_lambda.arn
}

########################################
# Scheduled guarded scale-in (004 research R5): every 5 minutes the Lambda
# checks for 15 minutes of verified, incident-free recovery at desired 2 and
# scales back to 1 through the full guard sequence.
########################################

resource "aws_cloudwatch_event_rule" "scale_in_check" {
  name                = "${local.lambda_name}-scale-in-check"
  description         = "Periodic guarded scale-in check for the remediation Lambda."
  schedule_expression = "rate(5 minutes)"
}

resource "aws_cloudwatch_event_target" "scale_in_check" {
  rule  = aws_cloudwatch_event_rule.scale_in_check.name
  arn   = aws_lambda_function.selfheal.arn
  input = jsonencode({ source = "selfheal.scale-in-check" })
}

resource "aws_lambda_permission" "scale_in_check" {
  statement_id  = "AllowScaleInScheduleInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.selfheal.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.scale_in_check.arn
}
