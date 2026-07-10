output "public_dns" {
  description = "Public DNS of the Grafana instance (UI on :3000)."
  value       = aws_instance.grafana.public_dns
}

output "public_ip" {
  description = "Public IP of the Grafana instance."
  value       = aws_instance.grafana.public_ip
}
