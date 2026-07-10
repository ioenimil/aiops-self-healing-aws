# Quickstart: Baseline Platform with Golden Signal Observability

End-to-end validation guide. Contracts: [app-api.md](contracts/app-api.md), [observability.md](contracts/observability.md).

## Prerequisites

- AWS credentials for a sandbox account, region `eu-west-1`
- Terraform ≥ 1.9, k6, curl, jq
- (App unit tests) Python 3.12: `cd app && pip install -r requirements.txt && pytest`

## 1. Provision from zero (SC-001)

```bash
cd infra
cp terraform.tfvars.example terraform.tfvars   # set grafana_admin_password
terraform init
terraform apply
```

Expected: apply succeeds with no manual steps. Capture outputs:

```bash
export APP_URL="http://$(terraform output -raw alb_dns_name)"
export GRAFANA_URL="$(terraform output -raw grafana_url)"
```

Verify app is serving (may take ~3–5 min after apply for instance boot):

```bash
curl -s $APP_URL/          # {"message":"ok","instance_id":"i-..."}
curl -s $APP_URL/health    # {"status":"healthy",...}
```

## 2. Golden Signals live within 5 minutes (SC-002)

```bash
k6 run -e APP_URL=$APP_URL loadgen/steady-traffic.js   # leave running
```

Open `$GRAFANA_URL`, log in (admin / password from tfvars), open the **Golden Signals** dashboard (pre-provisioned — no setup). Within 5 minutes all panels show data: latency p50/p95/p99, request count, error rate ≈ 0%, CPU %, memory %.

## 3. Chaos moves the signals (SC-003, SC-004)

With k6 still running:

```bash
# Errors → error-rate panel rises to ~50%, then back
curl -X POST "$APP_URL/chaos/errors?rate=0.5"
# wait ~2 dashboard refreshes, observe panel ≈ 50%
curl -X POST "$APP_URL/chaos/reset"

# Latency → percentile panels rise
curl -X POST "$APP_URL/chaos/latency?ms=1500"
curl -X POST "$APP_URL/chaos/reset"

# CPU → CPU % panel rises for the duration
curl -X POST "$APP_URL/chaos/cpu?seconds=120"
```

Validation of guardrails (state unchanged, HTTP 422):

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$APP_URL/chaos/errors?rate=1.5"   # 422
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$APP_URL/chaos/latency?ms=-5"     # 422
```

`/health` stays 200 throughout — no instance replacement during demos.

## 4. Self-healing instance replacement (SC-005)

```bash
aws ec2 terminate-instances --instance-ids <current-app-instance-id> --region eu-west-1
```

Expected: ALB returns 5xx briefly (visible in the error panel — signals stay honest), ASG launches a replacement, `curl $APP_URL/` succeeds again within ~5 min, and chaos state on the new instance is default (in-memory state not persisted).

## 5. DevOps Guru scoped coverage (SC-006)

```bash
aws devops-guru get-resource-collection --resource-collection-type AWS_TAGS --region eu-west-1
```

Expected: tag key `devops-guru-<project>` listed; no account-wide coverage. (Insights require days of baseline — enablement is all this feature verifies.)

## 6. Structured logs

```bash
aws logs tail "$(terraform output -raw app_log_group)" --region eu-west-1 --since 5m
```

Expected: one JSON object per request with timestamp/method/path/status/duration_ms/chaos fields.

## 7. Teardown (SC-001)

```bash
terraform destroy
```

Expected: completes cleanly; no stack-tagged resources remain (spot-check EC2, ALB, log groups).
