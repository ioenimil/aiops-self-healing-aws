output "lambda_function_name" {
  description = "Analysis Lambda function name."
  value       = aws_lambda_function.analysis.function_name
}

output "analysis_switch_parameter" {
  description = "SSM Parameter name of the analysis-only switch."
  value       = aws_ssm_parameter.analysis_switch.name
}

output "log_group_name" {
  description = "CloudWatch log group of the analysis Lambda."
  value       = aws_cloudwatch_log_group.lambda.name
}
