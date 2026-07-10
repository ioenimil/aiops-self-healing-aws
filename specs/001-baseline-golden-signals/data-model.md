# Data Model: Baseline Platform with Golden Signal Observability

**Date**: 2026-07-06 | **Plan**: [plan.md](plan.md)

This feature has no persistent datastore. The "data" is in-memory chaos state, a log schema, and metric series.

## ChaosState (in-memory, per app instance)

| Field | Type | Default | Validation | Notes |
|-------|------|---------|------------|-------|
| `error_rate` | float | 0.0 | 0.0 ≤ rate ≤ 1.0 | Fraction of `/` requests that return HTTP 500 |
| `latency_ms` | int | 0 | 0 ≤ ms ≤ 30000 | Fixed delay added to `/` responses |
| `cpu_burn_until` | timestamp \| null | null | derived from `seconds`, 0 ≤ s ≤ 300 | Deadline for the CPU-burn daemon thread; null = not burning |

**State transitions**:

- `POST /chaos/errors?rate=r` → `error_rate = r` (replaces previous value)
- `POST /chaos/latency?ms=n` → `latency_ms = n`
- `POST /chaos/cpu?seconds=n` → starts burner thread, `cpu_burn_until = now + n`; a new call replaces the deadline
- `POST /chaos/reset` → all fields to defaults; burner thread signaled to stop
- Instance restart/replacement → state reset to defaults (implicit; nothing persisted)

**Invariants**: faults never apply to `/health` or `/chaos/*`; invalid input leaves state unchanged (HTTP 422).

## RequestLogEntry (JSON, one per request, → CloudWatch log group `/<project>/app`)

| Field | Type | Example |
|-------|------|---------|
| `timestamp` | ISO-8601 string | `2026-07-06T12:00:00.123Z` |
| `level` | string | `INFO` / `ERROR` (ERROR for 5xx) |
| `method` | string | `GET` |
| `path` | string | `/` |
| `status` | int | 200 |
| `duration_ms` | float | 12.4 |
| `instance_id` | string | `i-0abc...` |
| `chaos` | object | `{"error_rate": 0.5, "latency_ms": 0, "cpu_burning": false}` |

## Metric series (CloudWatch)

| Signal | Namespace / Metric | Dimensions | Stat |
|--------|--------------------|------------|------|
| Latency | `AWS/ApplicationELB TargetResponseTime` | LoadBalancer, TargetGroup | p50, p95, p99 |
| Traffic | `AWS/ApplicationELB RequestCount` | LoadBalancer, TargetGroup | Sum |
| Errors | metric math: `FILL(HTTPCode_Target_5XX_Count,0) / RequestCount * 100` | LoadBalancer, TargetGroup | Sum inputs |
| Saturation (CPU) | `AWS/EC2 CPUUtilization` | AutoScalingGroupName | Average |
| Saturation (mem) | `CWAgent mem_used_percent` | AutoScalingGroupName | Average |

## Infrastructure entities (Terraform-managed, key attributes only)

- **VPC**: 2 public subnets, 2 AZs, project-tagged.
- **App ASG**: desired 1 / min 1 / max 2, t3.micro AL2023, launch template with user-data (Docker Compose + systemd + CW Agent), health check type ELB.
- **ALB + Target Group**: HTTP :80, health check `GET /health` (healthy 2, unhealthy 2, interval 15s).
- **Log group**: `/<project>/app`, retention 7 days (lab).
- **SSM Parameter**: CloudWatch Agent JSON config.
- **Grafana instance**: t3.micro, read-only CloudWatch IAM role, provisioned data source + dashboard files.
- **DevOps Guru resource collection**: `AWS_TAGS`, tag key `devops-guru-<project>`.
