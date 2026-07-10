# Chaos Experiment Suite — Hypotheses & Results

Feature `002-chaos-experiment-suite`. Every experiment is code-defined, has a
stated hypothesis, a bounded blast radius, and an explicit abort condition
before it is run (Constitution Principle III, FR-013/FR-014). Observed-result
cells are filled after each acceptance run (SC-006).

## Hypothesis table

| experiment | tool | hypothesis | expected_healing_tier | observed_result |
|---|---|---|---|---|
| error-spike | app `/chaos/*` (`run-app-experiment.sh error-spike 0.5`) | With steady k6 load, the Grafana error-rate panel rises above 5% within ~2 min of injection and returns to ~0% within ~2 min of the automatic reset. | n/a — observation only | ✅ 2026-07-07: 300s hold, k6 saw 50.85% 5xx (1540/3028) during the hold; spot checks 24/40 5xx mid-hold and 0/30 after the automatic reset; runner exit 0 (SC-001). |
| latency | app `/chaos/*` (`run-app-experiment.sh latency 2000`) | The p95 latency panel rises by ~2s during the hold and returns to baseline after reset; error rate stays ~0%. | n/a — observation only | ✅ 2026-07-07: 120s hold, k6 p95 2.18s / median 2.13s (baseline ~0.13s), 0% failed requests; latency back to ~0.28s immediately after auto-reset; runner exit 0. |
| cpu-burn | app `/chaos/*` (`run-app-experiment.sh cpu 120`) | The instance CPU % (saturation) panel rises during the burn window and recovers when the burn expires or is reset; traffic keeps being served. | n/a — observation only | ✅ 2026-07-07: 120s burn, ASG CPUUtilization max rose ~5% → ~40% during the window and recovered after; traffic served throughout (10/10 spot checks 200, k6 0% failed); runner exit 0. |
| fis-instance-termination | AWS FIS (`run-fis-experiment.sh instance-termination`) | Exactly one tag-matched instance is terminated; the ASG (ELB health checks) launches a replacement and the ALB routes around the dead target, so 5xx shows at most a brief transient and the ASG returns to desired healthy count. | Tier 0 (ASG + ALB) | ✅ 2026-07-07: experiment EXPa2sHTqVhmJa8qsg completed (exit 0); exactly one tag-matched app instance terminated, Grafana host untouched; ASG launched a healthy replacement (InService within ~1 min); 5xx transient <1 min under steady load. First run exposed a targeting bug (Grafana shared the Project tag and was terminated) — fixed by propagating Project to ASG instances and matching Name=`<project>-app` in FIS targets + IAM conditions, then re-run successfully. |
| fis-cpu-stress | AWS FIS (`run-fis-experiment.sh cpu-stress`) | CPU stress via SSM RunCommand drives the CPU % panel high across the tag-matched fleet for the bounded window; if the 5xx rate breaches the stop ceiling, the experiment self-aborts (exit 10). | n/a — observation only (stop-condition guardrail exercised) | ✅ 2026-07-07: normal run EXPA1k3eFhpJqADS2N completed (exit 0) with ASG CPU pegged ~100% for the full PT5M window, 0% failed requests, recovery after. Stop-condition run (with error-spike 0.9 driving ~90% 5xx): experiment stopped by the CloudWatch alarm mid-run, runner exit 10 with stop reason printed (SC-004). Interrupted-run guarantee also verified: Ctrl-C mid-hold auto-reset the fault, 0/20 5xx before any manual reset (SC-005). |

## Guardrails per experiment

### error-spike
- **injected_fault**: probabilistic HTTP 500 on `GET /` at rate 0.5 (configurable 0..1), held 300s by default.
- **blast_radius**: process-local, `/` route only — `/health` and `/chaos/*` are always exempt (FR-015).
- **abort_condition**: trap-guaranteed `POST /chaos/reset` on any exit (Ctrl-C, error, or normal) plus the bounded `--hold` timeout.
- **self-healing (feature 003)**: with the remediation pipeline deployed, this
  experiment doubles as the end-to-end self-healing trigger. Hypothesis: within
  ~3 min of the spike, `<project>-target-5xx-rate` fires; the remediation
  Lambda passes its guards and the `<project>-restart-app` runbook restarts
  `demo-app.service` (clearing the in-memory fault); target health verifies and
  Slack receives a ✅ auto-resolved timeline; one `auto_resolved` record lands
  in `<project>-selfheal-incidents` (quickstart Scenario 1). Variants:
  kill switch `/selfheal/enabled=false` ⇒ no remediation, ⏸️ Slack notice,
  `disabled` record (Scenario 2); re-injection within the 15-min cooldown ⇒ no
  second restart, 🔁 loop escalation, `loop_escalated` record (Scenario 3).

### latency
- **injected_fault**: fixed delay (ms, 0..30000) on successful `GET /` responses, held 300s by default.
- **blast_radius**: process-local, `/` route only; health checks unaffected.
- **abort_condition**: trap-guaranteed reset + hold timeout.

### cpu-burn
- **injected_fault**: busy-loop CPU burn for N seconds (0..300) inside the app process.
- **blast_radius**: single app process on the instance that received the POST (use `LOOP` to cover a desired>1 fleet); self-expiring by duration.
- **abort_condition**: burn duration bound (≤300s) + trap-guaranteed reset.
- **self-healing (feature 004)**: with the tiered-escalation pipeline deployed,
  a sustained burn (≥ ~5 min at ≥80% fleet-average CPU) exercises the
  saturation remediation path. Hypothesis: within ~6 min
  `<project>-asg-cpu-high` fires (4-of-5 × 60 s); the Lambda routes the alarm
  to the `saturation` ladder and runs the `<project>-set-asg-capacity` runbook
  to desired 2 (never a restart); verification requires all targets healthy
  AND in-service = 2; one `failure_class=saturation` /
  `outcome=auto_resolved` item lands in `<project>-selfheal-incidents` and a
  green `attempt 1/2: scale_out_runbook` Slack message posts. After ≥15
  incident-free minutes the scheduled check scales back to 1
  (`outcome=scaled_in`, quickstart 004 Scenarios 1 & 3). A short burst
  (< 4 min) must trigger nothing (SC-006).
  **Observed (004)**: ⏳ pending — record run date, `asg-cpu-high` alarm
  timeline, `set-asg-capacity` execution ID, incident_id, and verdict after
  the deployed Scenario 1 run.

### fis-instance-termination
- **injected_fault**: `aws:ec2:terminate-instances` on exactly one instance (`COUNT(1)`).
- **blast_radius**: 1 instance matching tags `Project=<project>` AND `Name=<project>-app`; the Grafana host and anything else are not targetable (FR-007/FR-009).
- **abort_condition**: CloudWatch stop-condition alarm — ALB 5xx rate > 30% (2 of 3 × 60s datapoints) aborts the experiment (FR-010).

### fis-cpu-stress
- **injected_fault**: `AWSFIS-Run-CPU-Stress` via SSM RunCommand (stress-ng, all cores), time-boxed to `PT5M`.
- **blast_radius**: tag-matched app fleet (`Project=<project>` AND `Name=<project>-app`), time-boxed by the action duration.
- **abort_condition**: same 5xx-rate stop-condition alarm; a breach stops the experiment mid-run (SC-004, runner exit 10).
- **self-healing (feature 004)**: same saturation hypothesis as cpu-burn —
  the PT5M stress-ng window is long enough for the 4-of-5 CPU alarm, so the
  expected end state is a guarded scale-out 1→2, verified recovery, audited
  `saturation` incident, green rung-labelled Slack message, then automated
  scale-in after 15 quiet minutes. Error-rate forced-failure walks (restart →
  scale-out → `<!channel>` page, quickstart 004 Scenario 2) use the
  error-spike fault, not this experiment.
  **Observed (004)**: ⏳ pending — record the deployed Scenario 1 (saturation)
  and Scenario 2 (forced-failure ladder) runs with dates, execution/incident
  IDs, and hypothesis verdicts.
