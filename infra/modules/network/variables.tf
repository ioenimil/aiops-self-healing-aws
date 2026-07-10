variable "project" {
  description = "Project name for resource naming/tagging."
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC."
  type        = string
  default     = "10.20.0.0/16"
}

variable "availability_zones" {
  description = "List of AZs to spread the two public subnets across (must be exactly two)."
  type        = list(string)

  validation {
    condition     = length(var.availability_zones) == 2
    error_message = "Exactly two availability zones are required (ALB needs >=2 subnets; lab HA)."
  }
}
