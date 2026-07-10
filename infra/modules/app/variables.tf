variable "project" {
  description = "Project name for naming/tagging."
  type        = string
}

variable "region" {
  description = "AWS region (for user-data / awslogs config)."
  type        = string
}

variable "vpc_id" {
  description = "VPC to deploy the ALB and instances into."
  type        = string
}

variable "public_subnet_ids" {
  description = "Public subnets (>=2) for the ALB and ASG."
  type        = list(string)
}

variable "instance_type" {
  description = "EC2 instance type for app instances."
  type        = string
  default     = "t3.micro"
}

variable "app_log_group" {
  description = "CloudWatch log group name the awslogs driver ships container stdout to."
  type        = string
}

variable "app_log_group_arn" {
  description = "ARN of the app log group, for least-privilege logs IAM scoping."
  type        = string
}

variable "app_source_dir" {
  description = "Path to the app/ source directory delivered to instances via user-data."
  type        = string
}

variable "cw_agent_ssm_param" {
  description = "SSM parameter name holding the CloudWatch Agent config. Empty disables agent install (wired in US2/T021)."
  type        = string
  default     = ""
}

variable "cw_agent_ssm_param_arn" {
  description = "ARN of the CloudWatch Agent config SSM parameter (for ssm:GetParameter scoping). Empty until US2."
  type        = string
  default     = ""
}

variable "desired_capacity" {
  description = "ASG desired capacity."
  type        = number
  default     = 1
}

variable "min_size" {
  description = "ASG minimum size."
  type        = number
  default     = 1
}

variable "max_size" {
  description = "ASG maximum size."
  type        = number
  default     = 2
}
