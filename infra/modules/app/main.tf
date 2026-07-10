########################################
# App source packaging (registry-free)
########################################

# Runtime app files delivered to the instance (research.md R3). Enumerated
# explicitly so tests/, venvs, and caches never enter the image build context.
locals {
  app_runtime_files = [
    "__init__.py",
    "main.py",
    "chaos.py",
    "logging_config.py",
    "requirements.txt",
    "Dockerfile",
    "docker-compose.yml",
    ".dockerignore",
  ]
}

# Zip the app/ sources; the base64 payload is embedded in user-data and
# unpacked on the instance.
data "archive_file" "app" {
  type        = "zip"
  output_path = "${path.module}/.app-src.zip"

  dynamic "source" {
    for_each = local.app_runtime_files
    content {
      content  = file("${var.app_source_dir}/${source.value}")
      filename = source.value
    }
  }
}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-*-x86_64"]
  }
  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

locals {
  user_data = base64encode(templatefile("${path.module}/user_data.sh.tftpl", {
    region             = var.region
    app_log_group      = var.app_log_group
    cw_agent_ssm_param = var.cw_agent_ssm_param
    app_zip_b64        = filebase64(data.archive_file.app.output_path)
  }))
}

########################################
# IAM: app instance role (least privilege)
########################################

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "app" {
  name               = "${var.project}-app-instance"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

# T014: ship container stdout to the app log group only.
data "aws_iam_policy_document" "logs" {
  statement {
    sid    = "AppLogsToOwnGroup"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    # Streams live under the app log group; ":*" covers stream ARNs.
    resources = [
      var.app_log_group_arn,
      "${var.app_log_group_arn}:*",
    ]
  }
}

resource "aws_iam_role_policy" "logs" {
  name   = "app-logs"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.logs.json
}

# T021 (US2): CloudWatch Agent needs its config from SSM and permission to
# publish memory metrics. Only attached once the agent is enabled.
data "aws_iam_policy_document" "cw_agent" {
  count = var.cw_agent_ssm_param == "" ? 0 : 1

  statement {
    sid       = "ReadAgentConfig"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [var.cw_agent_ssm_param_arn]
  }

  statement {
    sid     = "PublishAgentMetrics"
    effect  = "Allow"
    actions = ["cloudwatch:PutMetricData"]
    # PutMetricData has no resource-level permissions in IAM; "*" is required
    # by AWS. Scope is limited by the action + the namespace the agent uses.
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "cw_agent" {
  count  = var.cw_agent_ssm_param == "" ? 0 : 1
  name   = "app-cw-agent"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.cw_agent[0].json
}

resource "aws_iam_instance_profile" "app" {
  name = "${var.project}-app-instance"
  role = aws_iam_role.app.name
}

########################################
# Security groups
########################################

# App instances accept HTTP only from the ALB (data-model.md / research.md R2).
resource "aws_security_group" "app" {
  name        = "${var.project}-app"
  description = "App instances: HTTP from ALB only"
  vpc_id      = var.vpc_id

  ingress {
    description     = "HTTP from ALB"
    from_port       = 80
    to_port         = 80
    protocol        = "tcp"
    security_groups = [module.alb.security_group_id]
  }

  egress {
    description = "All egress (package installs, ECR-free image pulls, CW)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.project}-app" }
}

########################################
# ALB + target group (pinned community module)
########################################

module "alb" {
  source  = "terraform-aws-modules/alb/aws"
  version = "~> 9.0"

  name    = "${substr(var.project, 0, 26)}-alb"
  vpc_id  = var.vpc_id
  subnets = var.public_subnet_ids

  # Public HTTP entry point for the lab.
  security_group_ingress_rules = {
    http = {
      from_port   = 80
      to_port     = 80
      ip_protocol = "tcp"
      cidr_ipv4   = "0.0.0.0/0"
    }
  }
  security_group_egress_rules = {
    to_app = {
      ip_protocol = "-1"
      cidr_ipv4   = "0.0.0.0/0"
    }
  }

  listeners = {
    http = {
      port     = 80
      protocol = "HTTP"
      forward = {
        target_group_key = "app"
      }
    }
  }

  target_groups = {
    app = {
      name_prefix = "app-"
      protocol    = "HTTP"
      port        = 80
      target_type = "instance"

      # ASG registers targets; do not create a static attachment.
      create_attachment = false

      health_check = {
        enabled             = true
        path                = "/health"
        protocol            = "HTTP"
        matcher             = "200"
        healthy_threshold   = 2
        unhealthy_threshold = 2
        interval            = 15
        timeout             = 5
      }
    }
  }
}

########################################
# ASG (pinned community module) — creates the launch template + user-data
########################################

module "asg" {
  source  = "terraform-aws-modules/autoscaling/aws"
  version = "~> 8.0"

  name = "${var.project}-app"

  min_size         = var.min_size
  max_size         = var.max_size
  desired_capacity = var.desired_capacity

  # ELB health so the ASG replaces instances the ALB deems unhealthy (FR-006).
  health_check_type   = "ELB"
  vpc_zone_identifier = var.public_subnet_ids

  # Launch template (T015): AL2023 t3.micro + user-data.
  launch_template_name        = "${var.project}-app"
  launch_template_description = "Demo app launch template"
  image_id                    = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  user_data                   = local.user_data
  security_groups             = [aws_security_group.app.id]

  # Detailed monitoring: 1-minute CPUUtilization datapoints so the CPU
  # saturation alarm can be M-of-N over a ~5-minute window (research 004 R1).
  enable_monitoring = true

  create_iam_instance_profile = false
  iam_instance_profile_arn    = aws_iam_instance_profile.app.arn

  # Register instances into the ALB target group.
  traffic_source_attachments = {
    alb = {
      traffic_source_identifier = module.alb.target_groups["app"].arn
      traffic_source_type       = "elbv2"
    }
  }

  tags = {
    Name = "${var.project}-app"
    # Propagated onto launched instances so FIS targeting and the FIS role's
    # tag conditions can match them (provider default_tags do not reach
    # ASG-launched instances).
    Project = var.project
  }
}
