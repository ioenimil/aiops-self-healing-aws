output "alarm_name" {
  description = "Name of the 5xx-rate detection alarm."
  value       = aws_cloudwatch_metric_alarm.target_5xx_rate.alarm_name
}

output "incidents_table_name" {
  description = "DynamoDB audit/cooldown table name (MTTR data source)."
  value       = aws_dynamodb_table.incidents.name
}

output "lambda_function_name" {
  description = "Remediation Lambda function name."
  value       = aws_lambda_function.selfheal.function_name
}

output "runbook_name" {
  description = "SSM Automation restart runbook document name."
  value       = aws_ssm_document.restart_app.name
}

output "cpu_alarm_name" {
  description = "Name of the CPU-saturation detection alarm."
  value       = aws_cloudwatch_metric_alarm.asg_cpu_high.alarm_name
}

output "capacity_runbook_name" {
  description = "SSM Automation set-asg-capacity runbook document name."
  value       = aws_ssm_document.set_asg_capacity.name
}

output "kill_switch_parameter" {
  description = "SSM Parameter name of the self-healing kill switch."
  value       = aws_ssm_parameter.kill_switch.name
}

output "alarm_rule_name" {
  description = "EventBridge rule routing alarm state changes to remediation — the analysis Lambda attaches as a second target (research 005 R1)."
  value       = aws_cloudwatch_event_rule.alarm_to_lambda.name
}

output "alarm_rule_arn" {
  description = "ARN of the alarm-state-change EventBridge rule."
  value       = aws_cloudwatch_event_rule.alarm_to_lambda.arn
}

output "incidents_table_arn" {
  description = "ARN of the DynamoDB incidents table (analysis audit enrichment)."
  value       = aws_dynamodb_table.incidents.arn
}

output "kill_switch_parameter_arn" {
  description = "ARN of the self-healing kill switch SSM parameter."
  value       = aws_ssm_parameter.kill_switch.arn
}
