# Research: Baseline Platform with Golden Signal Observability

**Date**: 2026-07-06 | **Plan**: [plan.md](plan.md)

No NEEDS CLARIFICATION markers remained in the Technical Context; research below records the decisions behind each technology/integration choice.

## R1. Terraform module strategy

- **Decision**: Single Terraform root in `infra/` with thin wrapper modules over pinned community modules: `terraform-aws-modules/vpc/aws (~> 5.x)`, `terraform-aws-modules/alb/aws (~> 9.x)`, `terraform-aws-modules/autoscaling/aws (~> 8.x)`; custom modules for observability, Grafana, and DevOps Guru. All provider and module versions pinned in `versions.tf`.
- **Rationale**: Mandated by Constitution Principle I (community modules for commodity infra, custom for the differentiated concerns). Single root keeps `terraform apply` from zero a one-command operation.
- **Alternatives considered**: Raw resources everywhere (more code to maintain, rejected by constitution); Terragrunt/multi-root (explicitly prohibited).

## R2. Networking topology

- **Decision**: One VPC with two public subnets across two AZs. App instances and Grafana live in public subnets with public IPs; security groups restrict app instances to ALB-originated traffic on the app port, and Grafana to port 3000.
- **Rationale**: Private subnets would require a NAT gateway (~$32/month + data), violating the free-tier-leaning cost constraint. Security groups provide the isolation that matters for a short-lived lab. Two AZs are required by the ALB anyway and give the ASG real HA.
- **Alternatives considered**: Private subnets + NAT (cost, rejected); single AZ (ALB requires ≥2 subnets; defeats HA story).

## R3. App runtime on EC2

- **Decision**: Amazon Linux 2023 t3.micro; user-data installs Docker + Compose plugin, writes `docker-compose.yml`, and registers a systemd unit (`demo-app.service`) that runs `docker compose up`. The app image is built inline on the instance from files delivered via user-data (app source baked into user-data/S3-free), keeping the stack registry-free.
- **Rationale**: Constitution mandates FastAPI containerized via Docker Compose managed as a systemd unit so "restart the service" is a meaningful future remediation. Building on-instance avoids needing ECR (extra cost/complexity) for a tiny single-file app; instances are cattle, boot time of ~2–3 min is acceptable.
- **Alternatives considered**: ECR + pre-built image (cleaner but adds a registry, image pipeline, and auth surface for no feature value yet — can be introduced later); running uvicorn directly via systemd without Docker (violates constitution's containerization requirement).

## R4. Structured logs to CloudWatch

- **Decision**: FastAPI middleware emits one JSON object per request (timestamp, method, path, status, duration_ms, instance_id, chaos flags) to stdout; Docker's `awslogs` logging driver ships container stdout to a dedicated log group (`/<project>/app`) created by Terraform. Instance role gets `logs:CreateLogStream`/`PutLogEvents` scoped to that group.
- **Rationale**: `awslogs` driver is zero extra processes and works natively with Docker Compose. JSON-per-line is what later log-based root-cause analysis (Bedrock feature) needs.
- **Alternatives considered**: CloudWatch Agent log collection (already running for metrics, but tailing container json-files is more configuration for the same result); Fluent Bit sidecar (overkill for one container).

## R5. Memory (and disk) metrics via CloudWatch Agent

- **Decision**: Install CloudWatch Agent via user-data; its JSON config is stored as an SSM Parameter created by Terraform and fetched at boot (`amazon-cloudwatch-agent-ctl -a fetch-config -c ssm:...`). Collect `mem_used_percent` (and `disk_used_percent` as a freebie) into the `CWAgent` namespace with `AutoScalingGroupName` appended as a dimension (`append_dimensions` + `aggregation_dimensions`), so dashboard queries aggregate across replaced instances.
- **Rationale**: SSM-parameter config keeps the agent config as code and editable without AMI/user-data changes. Aggregating by ASG name is the standard way to keep dashboards stable as instances churn.
- **Alternatives considered**: Config file inlined in user-data (works, but SSM parameter is the AWS-recommended pattern and reusable by later features); custom PutMetricData from the app (reinvents the agent).

## R6. Golden Signal metric sources

- **Decision**: Latency = ALB `TargetResponseTime` (p50/p95/p99 extended statistics); Traffic = ALB `RequestCount` (Sum); Errors = metric math `(HTTPCode_Target_5XX_Count / RequestCount) * 100` with 5xx FILLed to 0 when missing; Saturation = EC2 `CPUUtilization` (ASG dimension) + `CWAgent mem_used_percent` (ASG dimension). All ALB metrics at target level (`HTTPCode_Target_*`, not `HTTPCode_ELB_*`) per the spec's source-of-truth requirement.
- **Rationale**: ALB target-level metrics measure what the app actually returned, independent of app-side instrumentation, and are exactly what the spec names as source of truth. `FILL(m5xx, 0)` avoids gaps/misleading values when no errors occur; error *rate* not count per Constitution Principle V.
- **Alternatives considered**: App-emitted custom metrics (duplicate of ALB data, and spec forbids as source of truth); ELB-level 5xx codes (include LB-generated errors — useful later but not the target signal).

## R7. Grafana provisioning

- **Decision**: Grafana OSS (pinned major version) on a dedicated t3.micro, installed from Grafana's yum repo via user-data. File-based provisioning: `datasources/cloudwatch.yml` (CloudWatch data source using the instance role via default AWS SDK auth chain, region eu-west-1) and `dashboards/` provider pointing at a `golden-signals.json` dashboard file rendered by Terraform (`templatefile` for region/ALB/ASG identifiers). Admin password set from a Terraform variable (marked sensitive). Instance role: `cloudwatch:GetMetricData/ListMetrics/GetMetricStatistics`, `logs:*Get/Filter/Describe*` (read-only), `ec2:DescribeInstances/Regions`, `tag:GetResources` — several of these require `Resource: "*"` by AWS design (justifying comments in the policy).
- **Rationale**: File-based provisioning is Grafana's supported everything-as-code path — dashboard exists on first boot, no clicking. Instance-role auth avoids static AWS keys.
- **Alternatives considered**: Amazon Managed Grafana (constitution says self-hosted on EC2); Grafana in Docker (fine, but a plain package install is one less layer on a single-purpose box and the constitution's Docker mandate applies to the app, not Grafana); Grafana API + separate provisioning step (breaks single-apply requirement).

## R8. DevOps Guru scoping

- **Decision**: `aws_devopsguru_resource_collection` with type `AWS_TAGS`, using tag key `devops-guru-<project>` (DevOps Guru requires the tag key to begin with `devops-guru-`) applied to the stack's resources via Terraform default tags/module tags. Enabled in the root module at first apply.
- **Rationale**: Tag-based scoping is the only mechanism that cleanly bounds coverage to this stack (constitution prohibits account-wide). Enabling in feature 001 starts the multi-day baseline clock as the spec requires.
- **Alternatives considered**: CloudFormation-stack-based scoping (stack is Terraform, not CFN); account-wide enablement (prohibited).

## R9. Load generation

- **Decision**: k6 script `loadgen/steady-traffic.js`: constant arrival of ~10 req/s against `GET /` on the ALB DNS name (passed via env var from a Terraform output), long/indefinite duration, small p95 threshold as a sanity check. Run from the operator's machine.
- **Rationale**: k6 is the spec's named suggestion, single-binary, scriptable, and its constant-arrival-rate executor keeps traffic steady regardless of latency injection (important so chaos-latency demos don't collapse the traffic signal).
- **Alternatives considered**: `hey`/`ab` (no sustained scripting/ramp control); cloud-side generator instance (extra cost; spec assumes operator-side).

## R10. Chaos endpoint semantics

- **Decision**: A single in-process `ChaosState` object (error_rate: float, latency_ms: int, cpu burner: thread handle + deadline). `/chaos/errors` validates `0 <= rate <= 1`; `/chaos/latency` and `/chaos/cpu` validate non-negative ints with sane upper bounds (latency ≤ 30 000 ms, cpu ≤ 300 s) as stop-condition guardrails. Faults apply only to `/` — `/health` and `/chaos/*` are exempt so health checks never fail from injected faults and reset is always reachable. CPU burn runs in a daemon thread that exits at its deadline.
- **Rationale**: Spec requires per-instance in-memory state and validation; exempting `/health` keeps the ASG from replacing instances mid-demo (spec edge case); upper bounds honor Constitution Principle III's guardrail spirit.
- **Alternatives considered**: Fault state in SSM/Redis (violates spec's in-memory requirement); applying latency to all routes including health (self-kill during demos, rejected by spec edge case).

## R11. Testing approach

- **Decision**: pytest + FastAPI TestClient for the app: endpoint status codes, chaos parameter validation (reject rate>1, negative values), error-rate statistical behavior (with seeded RNG), reset semantics, health exemption. IaC gate: `terraform fmt -check`, `terraform validate`, and a successful `terraform plan` in CI-less local workflow. End-to-end validation lives in quickstart.md.
- **Rationale**: Constitution's unit-test mandate targets Lambda decision logic (later features), but the chaos-state logic is cheap to test and the demo depends on it behaving exactly as specified.
- **Alternatives considered**: Terratest/localstack integration tests (heavyweight for a lab; deferred).
