# Quickstart: Hypothesis-Driven Chaos Experiment Suite

Feature `002-chaos-experiment-suite`. Validates the acceptance scenarios
(SC-001…SC-006) end to end. All steps are code — **no AWS console**.

## Prerequisites

- Feature 001 platform deployed (`terraform -chdir=infra apply`) and healthy.
- Operator machine has `terraform`, `aws` CLI (creds for the lab account,
  region `eu-west-1`), `k6`, and `curl` on PATH.
- Export the ALB URL and confirm health:
  ```bash
  export APP_URL="http://$(terraform -chdir=infra output -raw alb_dns_name)"
  curl -sS "$APP_URL/health"      # => {"status":"healthy",...}
  ```
- Have the Grafana Golden Signals dashboard open (`terraform -chdir=infra
  output -raw grafana_url`) to watch panels move.

## 0. Apply the chaos infrastructure

```bash
terraform -chdir=infra fmt -check
terraform -chdir=infra validate
terraform -chdir=infra plan      # expect: 2 FIS templates, 1 alarm, 1 role, 1 policy attachment
terraform -chdir=infra apply
```

Confirm outputs exist:
```bash
terraform -chdir=infra output fis_instance_termination_template_id
terraform -chdir=infra output fis_cpu_stress_template_id
terraform -chdir=infra output stop_condition_alarm_name
```

## 1. Error-spike experiment (SC-001, US1-P1)

```bash
chaos/run-app-experiment.sh error-spike 0.5 --hold 300
```

**Expect**: k6 starts; within one dashboard refresh the **error-rate panel
rises above 5%** and stays elevated ~5 min; on completion the runner auto-resets
and the panel returns to **~0%**. (Repeat with `latency 1500` and `cpu 120` to
see the latency and saturation panels move — US1 scenarios 2–3.)

## 2. Interrupted-run reset guarantee (SC-005)

```bash
chaos/run-app-experiment.sh error-spike 0.5 --hold 600
# press Ctrl-C mid-hold
curl -sS "$APP_URL/chaos/reset"   # snapshot should already show no active fault
```

**Expect**: after Ctrl-C the app is already reset (error rate back to baseline);
the extra reset is a no-op.

## 3. FIS instance termination — Tier 0 healing (SC-002, US2-P2)

Start steady load first, then the experiment:
```bash
k6 run -e APP_URL="$APP_URL" loadgen/steady-traffic.js &   # or leave a runner going
chaos/run-fis-experiment.sh instance-termination
```

**Expect**: one tag-matched instance is terminated; the ASG launches a
replacement and returns to desired healthy count; the ALB routes around the
dead target. Error-rate panel shows **at most a brief transient, no sustained
5xx elevation**. Script exits `0` (completed). Verify recovery:
```bash
aws autoscaling describe-auto-scaling-groups \
  --auto-scaling-group-names "$(terraform -chdir=infra output -raw asg_name)" \
  --query 'AutoScalingGroups[0].Instances[].LifecycleState'
```

## 4. CPU-stress experiment (US3-P3)

```bash
chaos/run-fis-experiment.sh cpu-stress
```

**Expect**: CPU % (saturation) panel rises during the action window, then
returns toward baseline when the action ends.

## 5. Stop-condition abort (SC-004)

Drive 5xx above the ceiling, then run an FIS experiment and watch it abort:
```bash
chaos/run-app-experiment.sh error-spike 0.9 --hold 600 &   # push 5xx > 30% ceiling
chaos/run-fis-experiment.sh cpu-stress
```

**Expect**: the FIS experiment **stops on the CloudWatch stop-condition alarm**;
`run-fis-experiment.sh` exits `10` (stopped) and prints the stop reason. Then
reset: `curl -sS "$APP_URL/chaos/reset"`.

## 6. Hypothesis table (SC-006)

Open `chaos/experiments.md`; confirm every experiment row has its hypothesis,
tool, blast radius, abort condition, and expected healing tier, and fill the
**Observed Result** column with what you saw in steps 1–5.

## Teardown

```bash
curl -sS "$APP_URL/chaos/reset"          # ensure app un-faulted
terraform -chdir=infra destroy           # removes chaos module + all of feature 001
```
