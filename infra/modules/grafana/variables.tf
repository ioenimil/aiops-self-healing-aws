variable "project" {
  description = "Project name for naming/tagging."
  type        = string
}

variable "region" {
  description = "AWS region (dashboard queries + data source default region)."
  type        = string
}

variable "vpc_id" {
  description = "VPC to place the Grafana instance in."
  type        = string
}

variable "subnet_id" {
  description = "Public subnet for the Grafana instance."
  type        = string
}

variable "instance_type" {
  description = "EC2 instance type for Grafana."
  type        = string
  default     = "t3.micro"
}

variable "admin_password" {
  description = "Grafana admin password (sensitive)."
  type        = string
  sensitive   = true
}

variable "grafana_version" {
  description = "Pinned Grafana OSS package version."
  type        = string
  default     = "11.2.0"
}

variable "alb_arn_suffix" {
  description = "ALB ARN suffix (CloudWatch LoadBalancer dimension)."
  type        = string
}

variable "target_group_arn_suffix" {
  description = "Target group ARN suffix (CloudWatch TargetGroup dimension)."
  type        = string
}

variable "asg_name" {
  description = "App ASG name (CloudWatch AutoScalingGroupName dimension)."
  type        = string
}
