# Contract: Observability Surface

## Terraform outputs (root module)

| Output | Description |
|--------|-------------|
| `alb_dns_name` | Public URL of the app (feed to k6 via `APP_URL`) |
| `grafana_url` | `http://<grafana-public-dns>:3000` |
| `app_log_group` | CloudWatch log group name for app JSON logs |
| `asg_name` | App Auto Scaling Group name (metric dimension) |

## Grafana dashboard: "Golden Signals" (provisioned, UID `golden-signals`)

| Panel | Series | Source |
|-------|--------|--------|
| Latency | p50, p95, p99 of `TargetResponseTime` | AWS/ApplicationELB, target group scoped |
| Traffic | `RequestCount` Sum per interval | AWS/ApplicationELB |
| Error rate (%) | metric math `FILL(m5xx,0)/mreq*100` where m5xx=`HTTPCode_Target_5XX_Count` Sum, mreq=`RequestCount` Sum | CloudWatch metric-math expression |
| CPU % | `CPUUtilization` Average by AutoScalingGroupName | AWS/EC2 |
| Memory % | `mem_used_percent` Average by AutoScalingGroupName | CWAgent namespace |

Requirements:

- Data source `CloudWatch` provisioned at boot (instance-role auth, region `eu-west-1`); dashboard present on first login with no manual steps.
- Error panel displays a percentage (0–100), never a raw count; must not render misleading values when `RequestCount` is 0 (FILL + Grafana no-value handling).
- Panels aggregate across instance replacement (ASG-level dimensions, not instance IDs).

## CloudWatch Agent config (SSM parameter)

- Collects `mem_used_percent` (60 s interval) into `CWAgent` namespace with `append_dimensions: AutoScalingGroupName` and `aggregation_dimensions: [["AutoScalingGroupName"]]`.

## Log group

- Name `/<project>/app`; one JSON object per line matching RequestLogEntry in [data-model.md](../data-model.md); retention 7 days.

## DevOps Guru

- Resource collection type `AWS_TAGS`, tag key `devops-guru-<project>`; every stack resource carries this tag; coverage must show only this stack's resources.

## k6 load generator (`loadgen/steady-traffic.js`)

- Reads target from `APP_URL` env var; constant-arrival-rate ~10 req/s of `GET /`; runs until stopped (or a long fixed duration); traffic rate independent of response latency.
