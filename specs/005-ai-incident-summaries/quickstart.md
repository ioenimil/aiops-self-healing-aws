# Quickstart: AI-Assisted Incident Summaries & Anomaly Insight Capture

Validation scenarios proving the feature end-to-end. See [contracts/](contracts/) and [data-model.md](data-model.md) for message/record shapes.

## Prerequisites

- Feature 003/004 stack deployed (`terraform apply` in `infra/` clean), self-healing armed: `/selfheal/enabled = true`.
- **Bedrock model access enabled** for the chosen model (Amazon Nova Lite) in eu-west-1 (one-time console acknowledgement under Bedrock → Model access). Verify:
  `aws bedrock list-foundation-models --region eu-west-1 --query "modelSummaries[?contains(modelId,'nova-lite')].modelId"`
- `bedrock_model_id` set in `infra/terraform.tfvars`; `terraform apply` includes `module.analysis`.
- Unit tests green: `python -m pytest analysis/tests remediation/tests`
- IaC gates: `terraform fmt -check && terraform validate && terraform plan` (no drift).

## Scenario 1 — AI summary on a chaos-induced incident (US1 / SC-002, SC-006)

1. Start k6 baseline load (`loadgen/`).
2. Inject the error-spike fault: `curl -X POST http://$ALB/chaos/error-rate ...` (per feature 002 experiment).
3. Wait for the 5xx-rate alarm → remediation runs as before (restart rung, Slack timeline messages).
4. **Expect within ~2–3 min of the alarm**: a follow-up Slack message `🧠 AI analysis — <alarm>` containing root cause, confidence, recommended action, and evidence quoting actual error-log fragments from the injected fault.
5. Verify audit enrichment:
   `aws dynamodb query ... --key-condition "pk = :a"` → latest incident item has `ai_analysis.status = "succeeded"` with `input_tokens`/`output_tokens`.

**Pass**: summary references real log evidence (SC-002); an engineer can state the root cause from Slack alone (SC-006).

## Scenario 2 — No evidence ⇒ no fabrication (FR-007 edge case)

1. Trigger an alarm state without app error logs (e.g. `aws cloudwatch set-alarm-state --alarm-name <cpu-alarm> --state-value ALARM --state-reason "test"`).
2. **Expect**: AI summary states no application log evidence was found, `confidence: low`.

## Scenario 3 — Fail-open: broken AI never touches remediation (US2 / SC-003)

1. Break the analysis path only, e.g. set env `BEDROCK_MODEL_ID` to a bogus id via a temporary tfvars change (or deny model access).
2. Re-run Scenario 1's fault injection; record remediation timeline (alarm ts → verified ts) from Slack/DynamoDB.
3. **Expect**: remediation timeline statistically unchanged vs Scenario 1 (SC-003); Slack shows `🧠 AI analysis unavailable — …` with a reason (SC-001); incident item has `ai_analysis.status = "failed"`.
4. Confirm structurally: `git diff --stat <pre-feature-tag> -- remediation/` shows no behavioral changes to the remediation package.
5. Restore the model id.

## Scenario 4 — Analysis kill switch (FR-009)

1. `aws ssm put-parameter --name /selfheal/analysis-enabled --value "false" --overwrite`
2. Trigger an incident. **Expect**: remediation runs normally; NO AI message; incident item `ai_analysis.status = "skipped", reason = "analysis_disabled"`.
3. Restore to `true`.

## Scenario 5 — DevOps Guru insight capture (US3 / SC-004)

1. Confirm coverage: `aws devops-guru get-resource-collection --resource-collection-type AWS_TAGS`.
2. Re-run the error-spike experiment with a sustained fault window (20–30 min) under k6 load, within the experiment's stop conditions.
3. Poll: `aws devops-guru list-insights --status-filter '{"ANY":{"Type":"REACTIVE","StartTimeRange":{"FromTime":<today>}}}'`
4. When an insight appears:
   - `aws devops-guru describe-insight --id <id>` and `aws devops-guru list-anomalies-for-insight --insight-id <id>` → merge into `docs/devops-guru-insight.json`
   - Console screenshots (insight overview + correlated metric graphs) → `docs/img/`
   - Narrative (hypothesis → fault → insight → correlation across ≥ 2 metrics) → `docs/devops-guru-insight.md`
5. If no insight after two runs: allow more baseline days, lengthen the fault window within guardrails, retry; document the attempt either way.

**Pass**: `docs/` contains JSON + screenshots showing the injected anomaly correlated across ≥ 2 metrics (SC-004).

## Scenario 6 — Cost check (SC-005 / FR-008)

From the Scenario 1 incident item: `cost ≈ input_tokens × nova_lite_in_price + output_tokens × nova_lite_out_price` (published per-million-token prices). **Pass**: well under $0.05 (expected ≪ $0.01).

---

## Results notes (implementation, 2026-07-09)

### Structural fail-open invariant (Scenario 3 / T017)

- `git status --short -- remediation/` shows no modifications to any Python
  file in the remediation package during feature 005 implementation; the only
  remediation-side change is additive Terraform **outputs**
  (`infra/modules/remediation/outputs.tf`: alarm rule name/ARN, table ARN,
  kill-switch ARN) consumed by the new `analysis` module. No behavioral
  change; `python -m pytest remediation/tests` stays green (57 passed).
- The analysis Lambda is a *second target* on the existing EventBridge alarm
  rule (`retry_policy.maximum_retry_attempts = 0`, reserved concurrency 1) —
  it cannot delay or retry into the remediation invocation by construction.
- Deployed validation procedure: after `terraform apply`, run Scenario 3 as
  written (bogus `bedrock_model_id` via tfvars → re-inject fault → compare
  alarm-ts → verified-ts remediation timeline vs Scenario 1 baseline).

### Scenario 5 evidence (US3) — captured

- Coverage confirmed: `get-resource-collection` returns app boundary
  `devops-guru-aiops-selfheal` with TagValues `["*"]`.
- The 2026-07-08 error-spike session produced reactive insight
  `…AWfW4bd…` (`HTTPCode_Target_5XX_Count` anomalous, 18:41–19:00 UTC, 4 HIGH
  anomalous series) — exported to `docs/devops-guru-insight.json` with
  narrative in `docs/devops-guru-insight.md`. Console screenshots into
  `docs/img/` remain an operator step.

### Scenario 6 cost arithmetic (SC-005)

- To be read from the first deployed incident's `ai_analysis` token counts.
  Upper-bound check with the contract caps: 8,000 input + 500 output tokens
  on Amazon Nova Lite (≈ $0.06 / MTok in, $0.24 / MTok out) ⇒
  8,000×$0.00000006 + 500×$0.00000024 ≈ **$0.0006 worst case**, and typical
  incidents (~4 K in / ~200 out) ≈ **$0.0003** — well under the $0.05 bound.
