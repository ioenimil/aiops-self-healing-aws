output "app_log_group" {
  description = "Name of the app CloudWatch log group."
  value       = aws_cloudwatch_log_group.app.name
}

output "app_log_group_arn" {
  description = "ARN of the app log group (for least-privilege IAM scoping)."
  value       = aws_cloudwatch_log_group.app.arn
}

output "cw_agent_ssm_param_name" {
  description = "Name of the SSM parameter holding the CloudWatch Agent config."
  value       = aws_ssm_parameter.cw_agent_config.name
}

output "cw_agent_ssm_param_arn" {
  description = "ARN of the CloudWatch Agent config SSM parameter."
  value       = aws_ssm_parameter.cw_agent_config.arn
}
