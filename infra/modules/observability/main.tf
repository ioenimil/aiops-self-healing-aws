# Observability substrate: the app log group (US1 depends on it for the awslogs
# driver) and the CloudWatch Agent config parameter (US2 / T020).

# App JSON logs land here (research.md R4, contracts/observability.md).
resource "aws_cloudwatch_log_group" "app" {
  name              = "/${var.project}/app"
  retention_in_days = var.log_retention_days
}

# --- CloudWatch Agent config as an SSM parameter (T020) ---
# mem_used_percent at 60s, dimensioned/aggregated by AutoScalingGroupName so
# dashboards stay stable across instance replacement (research.md R5).
locals {
  cw_agent_config = jsonencode({
    agent = {
      metrics_collection_interval = 60
    }
    metrics = {
      namespace = "CWAgent"
      append_dimensions = {
        AutoScalingGroupName = "$${aws:AutoScalingGroupName}"
      }
      aggregation_dimensions = [["AutoScalingGroupName"]]
      metrics_collected = {
        mem = {
          measurement                 = ["mem_used_percent"]
          metrics_collection_interval = 60
        }
        disk = {
          measurement                 = ["disk_used_percent"]
          resources                   = ["/"]
          metrics_collection_interval = 60
        }
      }
    }
  })
}

resource "aws_ssm_parameter" "cw_agent_config" {
  name  = "/${var.project}/cloudwatch-agent-config"
  type  = "String"
  value = local.cw_agent_config
}
