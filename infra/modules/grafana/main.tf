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
  dashboard_json = templatefile("${path.module}/files/golden-signals.json.tftpl", {
    project    = var.project
    region     = var.region
    alb_suffix = var.alb_arn_suffix
    tg_suffix  = var.target_group_arn_suffix
    asg_name   = var.asg_name
  })

  user_data = base64encode(templatefile("${path.module}/user_data.sh.tftpl", {
    grafana_version = var.grafana_version
    admin_password  = var.admin_password
    datasource_b64  = base64encode(file("${path.module}/files/datasource.yml"))
    provider_b64    = base64encode(file("${path.module}/files/dashboard-provider.yml"))
    dashboard_b64   = base64encode(local.dashboard_json)
  }))
}

########################################
# IAM: read-only CloudWatch/logs/EC2-describe for the data source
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

resource "aws_iam_role" "grafana" {
  name               = "${var.project}-grafana"
  assume_role_policy = data.aws_iam_policy_document.assume.json
}

data "aws_iam_policy_document" "grafana_readonly" {
  # CloudWatch metric reads. These actions have no resource-level permissions
  # in IAM; "*" is required by AWS. Access is read-only (Get/List only).
  statement {
    sid    = "CloudWatchRead"
    effect = "Allow"
    actions = [
      "cloudwatch:GetMetricData",
      "cloudwatch:GetMetricStatistics",
      "cloudwatch:ListMetrics",
      "cloudwatch:DescribeAlarmsForMetric",
      "cloudwatch:GetInsightRuleReport",
    ]
    resources = ["*"] # CloudWatch read APIs do not support resource ARNs.
  }

  # CloudWatch Logs read (Grafana Logs/Explore). Resource-level scoping is not
  # supported for these describe/query actions; "*" required by AWS.
  statement {
    sid    = "LogsRead"
    effect = "Allow"
    actions = [
      "logs:DescribeLogGroups",
      "logs:GetLogGroupFields",
      "logs:StartQuery",
      "logs:StopQuery",
      "logs:GetQueryResults",
      "logs:GetLogEvents",
      "logs:FilterLogEvents",
    ]
    resources = ["*"] # Logs Insights query APIs require "*".
  }

  # EC2/tag describe for the CloudWatch data source's dimension discovery.
  # These describe actions have no resource-level permissions; "*" required.
  statement {
    sid    = "DescribeForDataSource"
    effect = "Allow"
    actions = [
      "ec2:DescribeInstances",
      "ec2:DescribeRegions",
      "tag:GetResources",
    ]
    resources = ["*"] # Describe/GetResources APIs require "*".
  }
}

resource "aws_iam_role_policy" "grafana_readonly" {
  name   = "grafana-readonly"
  role   = aws_iam_role.grafana.id
  policy = data.aws_iam_policy_document.grafana_readonly.json
}

resource "aws_iam_instance_profile" "grafana" {
  name = "${var.project}-grafana"
  role = aws_iam_role.grafana.name
}

########################################
# Security group + instance
########################################

resource "aws_security_group" "grafana" {
  name        = "${var.project}-grafana"
  description = "Grafana UI :3000"
  vpc_id      = var.vpc_id

  ingress {
    description = "Grafana UI"
    from_port   = 3000
    to_port     = 3000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"] # lab: open UI; real deployments would restrict.
  }

  egress {
    description = "All egress (CloudWatch APIs, package installs)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "${var.project}-grafana" }
}

resource "aws_instance" "grafana" {
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = [aws_security_group.grafana.id]
  iam_instance_profile        = aws_iam_instance_profile.grafana.name
  associate_public_ip_address = true
  user_data_base64            = local.user_data

  metadata_options {
    http_tokens   = "required" # IMDSv2 only
    http_endpoint = "enabled"
  }

  tags = { Name = "${var.project}-grafana" }
}
