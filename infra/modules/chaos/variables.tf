variable "project" {
  description = "Project name; used for resource naming, the Project tag FIS target filter, and IAM tag conditions."
  type        = string
}

variable "region" {
  description = "AWS region; used to construct the AWSFIS-Run-CPU-Stress SSM document ARN."
  type        = string
}

variable "alb_arn_suffix" {
  description = "ALB ARN suffix for the CloudWatch LoadBalancer dimension of the stop-condition alarm."
  type        = string
}

variable "target_group_arn_suffix" {
  description = "Target group ARN suffix for the CloudWatch TargetGroup dimension of the stop-condition alarm."
  type        = string
}

variable "app_instance_role_name" {
  description = "Name of the app instance role; gains AmazonSSMManagedInstanceCore so FIS SSM RunCommand can reach the instances."
  type        = string
}

variable "stop_5xx_ceiling_pct" {
  description = "Hard-ceiling 5xx rate (%) that aborts any running FIS experiment via the stop-condition alarm (FR-010)."
  type        = number
  default     = 30
}

variable "cpu_stress_duration" {
  description = "ISO-8601 duration of the FIS CPU-stress action (PT<n>M or PT<n>S)."
  type        = string
  default     = "PT5M"

  validation {
    condition     = can(regex("^PT[0-9]+[MS]$", var.cpu_stress_duration))
    error_message = "cpu_stress_duration must be an ISO-8601 duration of the form PT<n>M or PT<n>S."
  }
}

variable "cpu_stress_workers" {
  description = "stress-ng CPU worker count for the CPU-stress document (0 = all cores)."
  type        = number
  default     = 0
}
