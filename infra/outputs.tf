# Root outputs (contracts/observability.md).
# Placeholders during the Foundational phase so `terraform validate` passes with
# only the network module wired; each is replaced with the real module reference
# as the app (T018), observability/grafana (T025), and devops-guru (T033)
# modules are wired into main.tf.

output "vpc_id" {
  description = "ID of the stack VPC (foundation sanity output)."
  value       = module.network.vpc_id
}

output "alb_dns_name" {
  description = "Public URL host of the app (feed to k6 via APP_URL)."
  value       = module.app.alb_dns_name
}

output "grafana_url" {
  description = "Grafana base URL (http://<grafana-public-dns>:3000)."
  value       = "http://${module.grafana.public_dns}:3000"
}

output "app_log_group" {
  description = "CloudWatch log group name for the app JSON logs."
  value       = module.observability.app_log_group
}

output "asg_name" {
  description = "App Auto Scaling Group name (metric dimension)."
  value       = module.app.asg_name
}

output "fis_instance_termination_template_id" {
  description = "FIS template id consumed by chaos/run-fis-experiment.sh instance-termination."
  value       = module.chaos.fis_instance_termination_template_id
}

output "fis_cpu_stress_template_id" {
  description = "FIS template id consumed by chaos/run-fis-experiment.sh cpu-stress."
  value       = module.chaos.fis_cpu_stress_template_id
}

output "stop_condition_alarm_name" {
  description = "Shared 5xx-rate stop-condition alarm guarding all FIS experiments."
  value       = module.chaos.stop_condition_alarm_name
}

output "fis_role_arn" {
  description = "Dedicated least-privilege FIS execution role."
  value       = module.chaos.fis_role_arn
}
