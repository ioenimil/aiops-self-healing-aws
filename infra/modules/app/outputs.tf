output "alb_dns_name" {
  description = "Public DNS name of the app ALB."
  value       = module.alb.dns_name
}

output "asg_name" {
  description = "Name of the app Auto Scaling Group (metric dimension)."
  value       = module.asg.autoscaling_group_name
}

output "target_group_arn" {
  description = "ARN of the app target group."
  value       = module.alb.target_groups["app"].arn
}

output "alb_arn_suffix" {
  description = "ALB ARN suffix for CloudWatch LoadBalancer dimension."
  value       = module.alb.arn_suffix
}

output "target_group_arn_suffix" {
  description = "Target group ARN suffix for CloudWatch TargetGroup dimension."
  value       = module.alb.target_groups["app"].arn_suffix
}

output "instance_role_name" {
  description = "Name of the app instance IAM role (chaos module attaches SSM core for FIS RunCommand)."
  value       = aws_iam_role.app.name
}
