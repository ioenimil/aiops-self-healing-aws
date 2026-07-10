variable "project" {
  description = "Project name; used for naming and matching the project tag."
  type        = string
}

variable "region" {
  description = "AWS region (single-region stack, eu-west-1)."
  type        = string
}

variable "alb_arn_suffix" {
  description = "ALB ARN suffix for the CloudWatch LoadBalancer dimension."
  type        = string
}

variable "target_group_arn_suffix" {
  description = "Target group ARN suffix for the CloudWatch TargetGroup dimension."
  type        = string
}

variable "target_group_arn" {
  description = "Full target group ARN, used by the Lambda for DescribeTargetHealth recovery verification."
  type        = string
}

variable "asg_name" {
  description = "App Auto Scaling Group name the Lambda resolves restart targets from."
  type        = string
}

variable "slack_webhook_url" {
  description = "Slack incoming-webhook URL for incident notifications (never committed)."
  type        = string
  sensitive   = true
}

variable "lambda_source_dir" {
  description = "Path to the remediation/ Lambda source directory at the repo root."
  type        = string
}

variable "error_rate_threshold_pct" {
  description = "ALB target 5xx rate (%) above which the detection alarm fires."
  type        = number
  default     = 5
}

variable "kill_switch_name" {
  description = "SSM Parameter name of the self-healing kill switch."
  type        = string
  default     = "/selfheal/enabled"
}

variable "cooldown_seconds" {
  description = "Idempotency window: a remediation for the same alarm/target within this window escalates instead of restarting again."
  type        = number
  default     = 900
}

variable "cpu_threshold_pct" {
  description = "ASG fleet-average CPU (%) at or above which the saturation alarm fires (4 of 5 one-minute datapoints)."
  type        = number
  default     = 80
}

variable "scale_in_recovery_seconds" {
  description = "Sustained-recovery window: seconds of healthy, incident-free operation at desired 2 before the scheduled check scales back in to 1."
  type        = number
  default     = 900
}

variable "verify_timeout_seconds" {
  description = "Budget for the Lambda's post-remediation target-health verification polling."
  type        = number
  default     = 300
}
