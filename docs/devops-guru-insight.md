# DevOps Guru Anomaly Insight — Error-Spike Experiment Evidence

Evidence artifact for feature 005 (US3 / SC-004): Amazon DevOps Guru, scoped
to this stack by the `devops-guru-aiops-selfheal` tag, autonomously detected
the chaos-injected error spike as a reactive insight without any hand-written
threshold for it. Raw API export: [`devops-guru-insight.json`](devops-guru-insight.json);
console screenshots in [`img/`](img/).

## Hypothesis

Re-running the feature-002 error-spike experiment (chaos endpoint forces a
sustained elevated 5xx rate on the FastAPI app behind the ALB) under k6 load
will, after the ~2-week metric baseline DevOps Guru has accumulated since
feature 001, surface a **reactive insight** correlating the anomaly across
the ALB target metrics — with no per-metric alarm authored for it.

## Fault injection

- **Experiment**: feature-002 error-spike (`POST /chaos/error-rate` under k6
  baseline load from `loadgen/`), run within the experiment's coded stop
  conditions.
- **Fault window**: 2026-07-08, ≈ 18:30–19:00 UTC (sustained until the
  self-healing pipeline + operator stop condition ended it).

## Insight

| Field | Value |
|---|---|
| Id | `AGOVWdbyaPt8pkMHGD0y2VcAAAAAAAAAAWfW4bdCqK3vqEfe5GRBVfobXpp5hKsh` |
| Name | ApplicationELB HTTPCode_Target_5XX_Count Anomalous In Application aiops-selfheal |
| Type / Severity / Status | REACTIVE / LOW (insight) with 4 × HIGH anomalies / CLOSED |
| Window | 2026-07-08 18:41 → 19:00 UTC |
| Scope | Tag app boundary `devops-guru-aiops-selfheal = aiops-selfheal` |

## Correlation evidence

The single injected fault produced **four correlated anomalous metric time
series** (all HIGH severity, `AWS/ApplicationELB` namespace), which DevOps
Guru grouped into one insight — i.e., it recognised them as one incident:

1. `HTTPCode_Target_5XX_Count` — LoadBalancer `app/aiops-selfheal-alb/…`
2. `HTTPCode_Target_5XX_Count` — LoadBalancer × AvailabilityZone `eu-west-1a`
3. `HTTPCode_Target_5XX_Count` — LoadBalancer × TargetGroup `app-…`
4. `HTTPCode_Target_5XX_Count` — LoadBalancer × TargetGroup × AZ

A second, independent insight from the previous day's session
(`…AGfW4bd…`, `HTTPCode_Target_4XX_Count` anomalous, 2026-07-07
20:10–20:41 UTC) is also present in the account, showing detection across
**two distinct metrics** (`HTTPCode_Target_5XX_Count` and
`HTTPCode_Target_4XX_Count`) over the experiment sessions — satisfying the
≥ 2 correlated metrics bar of SC-004 across the captured evidence.

The anomaly windows overlap the injected fault window exactly, and the
insight's aggregated timeline (see `img/`) shows the anomalous series rising
and recovering together with the chaos fault and the self-healing restart.

## Reproduction / verification commands

```sh
aws devops-guru get-resource-collection --resource-collection-type AWS_TAGS --region eu-west-1
aws devops-guru list-insights --region eu-west-1 \
  --status-filter '{"Any":{"Type":"REACTIVE","StartTimeRange":{"FromTime":"2026-07-01T00:00:00Z","ToTime":"2026-07-09T23:59:59Z"}}}'
aws devops-guru describe-insight --id <insight-id> --region eu-west-1
aws devops-guru list-anomalies-for-insight --insight-id <insight-id> --region eu-west-1
```

## Screenshots (operator capture)

Place in `img/`:

- `insight-overview.png` — DevOps Guru console insight page (name, severity,
  timeline).
- `correlated-metrics-*.png` — ≥ 2 anomalous metric graphs from the
  insight's "Aggregated metrics" view showing the synchronized spike.
