variable "project" {
  description = "Project name; used for naming and matching the project tag."
  type        = string
}

variable "region" {
  description = "AWS region (single-region stack, eu-west-1)."
  type        = string
}

variable "alarm_rule_name" {
  description = "Name of the existing alarm-state-change EventBridge rule the analysis Lambda attaches to as a second target."
  type        = string
}

variable "alarm_rule_arn" {
  description = "ARN of the existing alarm-state-change EventBridge rule."
  type        = string
}

variable "log_group_name" {
  description = "App CloudWatch log group queried via Logs Insights for error-level evidence."
  type        = string
}

variable "log_group_arn" {
  description = "ARN of the app CloudWatch log group (StartQuery scoping)."
  type        = string
}

variable "asg_name" {
  description = "App Auto Scaling Group name for scaling-activity evidence."
  type        = string
}

variable "incidents_table_name" {
  description = "DynamoDB incidents table name (audit enrichment)."
  type        = string
}

variable "incidents_table_arn" {
  description = "DynamoDB incidents table ARN."
  type        = string
}

variable "kill_switch_parameter_name" {
  description = "SSM Parameter name of the global self-healing kill switch."
  type        = string
}

variable "kill_switch_parameter_arn" {
  description = "SSM Parameter ARN of the global self-healing kill switch."
  type        = string
}

variable "analysis_switch_name" {
  description = "SSM Parameter name of the analysis-only switch (FR-009)."
  type        = string
  default     = "/selfheal/analysis-enabled"
}

variable "target_group_arn" {
  description = "Full target group ARN — its suffix reconstructs the remediation incident pk for audit correlation (research 005 R7)."
  type        = string
}

variable "slack_webhook_url" {
  description = "Slack incoming-webhook URL for the AI-analysis follow-up messages (never committed)."
  type        = string
  sensitive   = true
}

variable "bedrock_model_id" {
  description = "Bedrock model or inference-profile id for the Haiku-class analysis model (pinned in terraform.tfvars, research 005 R2)."
  type        = string
}

variable "lambda_source_dir" {
  description = "Path to the analysis/ Lambda source directory at the repo root."
  type        = string
}

variable "settle_seconds" {
  description = "Pre-gather delay so app logs reach CloudWatch and remediation writes the incident item."
  type        = number
  default     = 75
}

variable "insights_poll_seconds" {
  description = "Maximum wait for the Logs Insights query to complete."
  type        = number
  default     = 30
}
