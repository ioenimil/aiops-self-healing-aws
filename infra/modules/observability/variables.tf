variable "project" {
  description = "Project name for naming/tagging."
  type        = string
}

variable "log_retention_days" {
  description = "Retention in days for the app log group (lab default 7)."
  type        = number
  default     = 7
}
