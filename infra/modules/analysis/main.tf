# AI incident-analysis sidecar (feature 005): the SAME EventBridge alarm rule
# that triggers remediation gets a second, independent target — this Lambda.
# It gathers bounded evidence (Logs Insights errors, ASG activities), asks
# Bedrock (Claude Haiku-class) for a grounded root-cause summary, posts a
# follow-up Slack message, and enriches the incident audit record. Fail-open
# is structural: nothing here sits in the remediation path.

data "aws_caller_identity" "current" {}

locals {
  lambda_name = "${var.project}-analysis"

  # A cross-region inference profile id (eu./us./global. prefix) resolves to
  # per-region foundation models; InvokeModel needs BOTH the profile ARN and
  # the underlying foundation-model ARNs (any region the profile routes to).
  base_model_id = replace(var.bedrock_model_id, "/^(eu|us|apac|global)\\./", "")

  bedrock_resources = [
    "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.current.account_id}:inference-profile/${var.bedrock_model_id}",
    "arn:aws:bedrock:*::foundation-model/${local.base_model_id}",
  ]
}

########################################
# Analysis-only switch (FR-009): operators can disable AI analysis without
# touching the global kill switch.
########################################

resource "aws_ssm_parameter" "analysis_switch" {
  name        = var.analysis_switch_name
  description = "AI-analysis switch: anything other than \"true\" skips analysis (remediation unaffected)."
  type        = "String"
  value       = "true"

  # Operators flip this with `aws ssm put-parameter` at runtime; Terraform
  # must never revert an operational disable on the next apply.
  lifecycle {
    ignore_changes = [value]
  }
}

########################################
# Analysis Lambda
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

# Least-privilege table from contracts/analysis-flow.md — read-only evidence
# gathering plus Slack/audit writes; no mutating infra permissions.
data "aws_iam_policy_document" "lambda" {
  statement {
    sid       = "InvokeAnalysisModel"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel"]
    resources = local.bedrock_resources
  }

  statement {
    sid       = "QueryAppErrorLogs"
    effect    = "Allow"
    actions   = ["logs:StartQuery", "logs:StopQuery"]
    resources = ["${var.log_group_arn}:*"]
  }

  statement {
    sid     = "ReadInsightsResults"
    effect  = "Allow"
    actions = ["logs:GetQueryResults"]
    # GetQueryResults takes only a runtime-generated query id and supports no
    # resource-level scoping; "*" is required. Read-only.
    resources = ["*"]
  }

  statement {
    sid     = "ReadScalingActivities"
    effect  = "Allow"
    actions = ["autoscaling:DescribeScalingActivities"]
    # Describe-only; the autoscaling Describe* APIs do not support
    # resource-level permissions (AWS limitation), so "*" is required.
    resources = ["*"]
  }

  statement {
    sid    = "EnrichIncidentAudit"
    effect = "Allow"
    actions = [
      "dynamodb:Query",
      "dynamodb:UpdateItem",
      "dynamodb:PutItem",
    ]
    resources = [var.incidents_table_arn]
  }

  statement {
    sid     = "ReadSwitches"
    effect  = "Allow"
    actions = ["ssm:GetParameter"]
    resources = [
      var.kill_switch_parameter_arn,
      aws_ssm_parameter.analysis_switch.arn,
    ]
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
  name   = "analysis"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

# Package only the runtime sources, laid out as an `analysis` package so
# imports match local pytest runs. boto3 is bundled in the runtime; Slack
# uses stdlib urllib — no third-party packaging (plan.md).
data "archive_file" "lambda" {
  type        = "zip"
  output_path = "${path.root}/.terraform/${local.lambda_name}.zip"

  source {
    content  = file("${var.lambda_source_dir}/__init__.py")
    filename = "analysis/__init__.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/handler.py")
    filename = "analysis/handler.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/engine.py")
    filename = "analysis/engine.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/context_gather.py")
    filename = "analysis/context_gather.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/bedrock.py")
    filename = "analysis/bedrock.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/aws.py")
    filename = "analysis/aws.py"
  }

  source {
    content  = file("${var.lambda_source_dir}/slack.py")
    filename = "analysis/slack.py"
  }
}

resource "aws_lambda_function" "analysis" {
  function_name    = local.lambda_name
  description      = "AI incident analysis: gather evidence → Bedrock root-cause summary → Slack follow-up + audit enrichment (fail-open sidecar)."
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.12"
  handler          = "analysis.handler.lambda_handler"
  filename         = data.archive_file.lambda.output_path
  source_code_hash = data.archive_file.lambda.output_base64sha256
  # Settle delay (75 s) + Insights poll (30 s) + Bedrock (30 s) + audit retry
  # (30 s) + overhead — hard ceiling on analysis time (contract).
  timeout     = 180
  memory_size = 256
  # One analysis at a time; combined with the zero-retry EventBridge target,
  # an incident gets at most one analysis (cost edge case in spec).
  reserved_concurrent_executions = 1

  environment {
    variables = {
      KILL_SWITCH_PARAM     = var.kill_switch_parameter_name
      ANALYSIS_SWITCH_PARAM = aws_ssm_parameter.analysis_switch.name
      LOG_GROUP_NAME        = var.log_group_name
      ASG_NAME              = var.asg_name
      INCIDENTS_TABLE       = var.incidents_table_name
      SLACK_WEBHOOK_URL     = var.slack_webhook_url
      BEDROCK_MODEL_ID      = var.bedrock_model_id
      TARGET_GROUP_ARN      = var.target_group_arn
      SETTLE_SECONDS        = tostring(var.settle_seconds)
      INSIGHTS_POLL_SECONDS = tostring(var.insights_poll_seconds)
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
}

########################################
# Trigger: second target on the EXISTING alarm rule (research 005 R1) —
# remediation and analysis consume the same event independently.
########################################

resource "aws_cloudwatch_event_target" "analysis" {
  rule      = var.alarm_rule_name
  target_id = "${local.lambda_name}-target"
  arn       = aws_lambda_function.analysis.arn

  # At most one analysis per alarm trigger (spec edge case on cost
  # multiplication): EventBridge never redelivers a failed invocation.
  retry_policy {
    maximum_retry_attempts       = 0
    maximum_event_age_in_seconds = 60
  }
}

resource "aws_lambda_permission" "eventbridge" {
  statement_id  = "AllowEventBridgeInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.analysis.function_name
  principal     = "events.amazonaws.com"
  source_arn    = var.alarm_rule_arn
}
