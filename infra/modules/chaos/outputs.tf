output "fis_instance_termination_template_id" {
  description = "FIS experiment template id for the instance-termination experiment."
  value       = aws_fis_experiment_template.instance_termination.id
}

output "fis_cpu_stress_template_id" {
  description = "FIS experiment template id for the CPU-stress experiment."
  value       = aws_fis_experiment_template.cpu_stress.id
}

output "stop_condition_alarm_name" {
  description = "Name of the shared 5xx-rate stop-condition alarm."
  value       = aws_cloudwatch_metric_alarm.stop_5xx_rate.alarm_name
}

output "fis_role_arn" {
  description = "ARN of the dedicated least-privilege FIS role."
  value       = aws_iam_role.fis.arn
}
