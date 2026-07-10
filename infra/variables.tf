variable "project" {
  description = "Project name; used for naming and the project tag applied to every resource."
  type        = string
  default     = "aiops-selfheal"
}

variable "region" {
  description = "Single AWS region for the whole stack (Constitution: eu-west-1 only)."
  type        = string
  default     = "eu-west-1"
}

variable "aws_profile" {
  description = "Named AWS CLI profile used for provider authentication."
  type        = string
  default     = "nsp-sandbox"
}

variable "instance_type" {
  description = "EC2 instance type for the app and Grafana instances."
  type        = string
  default     = "t3.micro"
}

variable "grafana_admin_password" {
  description = "Admin password for the self-hosted Grafana instance."
  type        = string
  sensitive   = true
}

variable "asg_desired_capacity" {
  description = "Desired number of app instances in the ASG."
  type        = number
  default     = 1
}

variable "asg_min_size" {
  description = "Minimum number of app instances in the ASG."
  type        = number
  default     = 1
}

variable "asg_max_size" {
  description = "Maximum number of app instances in the ASG."
  type        = number
  default     = 2
}

variable "log_retention_days" {
  description = "Retention for the app CloudWatch log group (lab default)."
  type        = number
  default     = 7
}

variable "slack_webhook_url" {
  description = "Slack incoming-webhook URL for self-healing incident notifications (sensitive — set in terraform.tfvars, never commit)."
  type        = string
  sensitive   = true
}

variable "selfheal_cooldown_seconds" {
  description = "Self-healing idempotency window: re-triggers within this window escalate instead of restarting again."
  type        = number
  default     = 900
}

variable "selfheal_verify_timeout_seconds" {
  description = "Budget for post-remediation recovery verification polling."
  type        = number
  default     = 300
}

variable "extra_tags" {
  description = "Additional tags merged into default_tags on top of the project tag and the devops-guru scoping tag."
  type        = map(string)
  default     = {}
}

variable "bedrock_model_id" {
  description = "Bedrock model or inference-profile id for the Haiku-class AI analysis (feature 005 — pin after `aws bedrock list-inference-profiles --region eu-west-1`)."
  type        = string
  default     = "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
}
