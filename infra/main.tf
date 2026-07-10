# Root module wiring for the baseline self-healing platform.
# Single root, single region (eu-west-1), one apply/destroy. See plan.md.

module "network" {
  source = "./modules/network"

  project            = var.project
  vpc_cidr           = "10.20.0.0/16"
  availability_zones = slice(data.aws_availability_zones.available.names, 0, 2)
}

module "observability" {
  source = "./modules/observability"

  project            = var.project
  log_retention_days = var.log_retention_days
}

module "app" {
  source = "./modules/app"

  project           = var.project
  region            = var.region
  vpc_id            = module.network.vpc_id
  public_subnet_ids = module.network.public_subnet_ids
  instance_type     = var.instance_type

  app_log_group     = module.observability.app_log_group
  app_log_group_arn = module.observability.app_log_group_arn
  app_source_dir    = "${path.root}/../app"

  # CloudWatch Agent wiring (US2): enables agent install + ssm/cloudwatch IAM.
  cw_agent_ssm_param     = module.observability.cw_agent_ssm_param_name
  cw_agent_ssm_param_arn = module.observability.cw_agent_ssm_param_arn

  desired_capacity = var.asg_desired_capacity
  min_size         = var.asg_min_size
  max_size         = var.asg_max_size
}

module "grafana" {
  source = "./modules/grafana"

  project       = var.project
  region        = var.region
  vpc_id        = module.network.vpc_id
  subnet_id     = module.network.public_subnet_ids[0]
  instance_type = var.instance_type

  admin_password = var.grafana_admin_password

  # CloudWatch dimensions for the Golden Signals dashboard.
  alb_arn_suffix          = module.app.alb_arn_suffix
  target_group_arn_suffix = module.app.target_group_arn_suffix
  asg_name                = module.app.asg_name
}

module "devops_guru" {
  source = "./modules/devops-guru"

  # Every resource carries this key via the provider default_tags (T006), so
  # tag-scoped coverage bounds DevOps Guru to exactly this stack.
  devops_guru_tag_key = local.devops_guru_tag_key
}

module "remediation" {
  source = "./modules/remediation"

  project = var.project
  region  = var.region

  # Detection-alarm dimensions + Lambda wiring (feature 003).
  alb_arn_suffix          = module.app.alb_arn_suffix
  target_group_arn_suffix = module.app.target_group_arn_suffix
  target_group_arn        = module.app.target_group_arn
  asg_name                = module.app.asg_name

  slack_webhook_url = var.slack_webhook_url
  lambda_source_dir = "${path.root}/../remediation"

  cooldown_seconds       = var.selfheal_cooldown_seconds
  verify_timeout_seconds = var.selfheal_verify_timeout_seconds
}

module "chaos" {
  source = "./modules/chaos"

  project = var.project
  region  = var.region

  # Stop-condition alarm dimensions + SSM registration for FIS RunCommand.
  alb_arn_suffix          = module.app.alb_arn_suffix
  target_group_arn_suffix = module.app.target_group_arn_suffix
  app_instance_role_name  = module.app.instance_role_name
}

module "analysis" {
  source = "./modules/analysis"

  project = var.project
  region  = var.region

  # Second target on the remediation alarm rule (feature 005 — structural
  # fail-open: analysis never runs inside the remediation invocation).
  alarm_rule_name = module.remediation.alarm_rule_name
  alarm_rule_arn  = module.remediation.alarm_rule_arn

  # Evidence sources + audit correlation.
  log_group_name   = module.observability.app_log_group
  log_group_arn    = module.observability.app_log_group_arn
  asg_name         = module.app.asg_name
  target_group_arn = module.app.target_group_arn

  incidents_table_name       = module.remediation.incidents_table_name
  incidents_table_arn        = module.remediation.incidents_table_arn
  kill_switch_parameter_name = module.remediation.kill_switch_parameter
  kill_switch_parameter_arn  = module.remediation.kill_switch_parameter_arn

  slack_webhook_url = var.slack_webhook_url
  bedrock_model_id  = var.bedrock_model_id
  lambda_source_dir = "${path.root}/../analysis"
}
