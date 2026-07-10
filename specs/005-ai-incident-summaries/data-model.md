# Data Model: AI-Assisted Incident Summaries & Anomaly Insight Capture

## AnalysisContext (in-memory, per invocation)

The evidence bundle gathered before the model call. Size-capped at ~24 KB total (research.md R3).

| Field | Type | Source | Notes |
|---|---|---|---|
| `alarm_name` | str | EventBridge event | correlation key |
| `alarm_description` | str | event detail | |
| `alarm_reason` | str | event `detail.state.reason` | threshold crossing narrative |
| `state_changed_at` | ISO-8601 str | event | defines the query window end |
| `error_logs` | list[LogLine] ≤ 50 | Logs Insights | each line ≤ 500 chars |
| `scaling_activities` | list[ScalingActivity] ≤ 10 | DescribeScalingActivities | last 1 h |
| `gather_errors` | list[str] | internal | partial-gather notes (e.g. "insights timed out") — passed to prompt as caveats |

**LogLine**: `{timestamp, message}` (message = the raw JSON log line, clipped).
**ScalingActivity**: `{start_time, status, description, cause}` (cause clipped to 300 chars).

## AiAnalysis (persisted — map attribute on the existing incident item)

Written by the analysis Lambda via `UpdateItem` on the incidents DynamoDB table (research.md R7). Never overwrites remediation fields.

| Field | Type | Req | Notes |
|---|---|---|---|
| `status` | `succeeded \| failed \| skipped` | ✅ | `skipped` = kill switch / analysis switch off |
| `reason` | str | on failed/skipped | e.g. `bedrock_timeout`, `analysis_disabled` |
| `model_id` | str | on succeeded | as invoked |
| `input_tokens` / `output_tokens` | int | on succeeded | from Converse usage — feeds SC-005 cost check |
| `latency_ms` | int | ✅ | total analysis duration |
| `root_cause` | str | on succeeded | ≤ ~120 words |
| `confidence` | `high \| medium \| low` | on succeeded | `low` forced when evidence empty or JSON parse fell back |
| `recommended_action` | str | on succeeded | |
| `evidence` | list[str] ≤ 5 | optional | quoted log fragments |
| `posted_to_slack` | bool | ✅ | mirrors remediation `notified` semantics |
| `analyzed_at` | ISO-8601 str | ✅ | |

**Fallback item** (incident row not found after one retry): standalone item `pk = alarm#<alarm_name>`, `sk = analysis#<analyzed_at>`, same `ai_analysis` fields flattened, plus `record_type: "analysis_orphan"`.

### State transitions

```
invoked ─ kill/analysis switch off ──────────────► skipped   (audit only, no Slack)
invoked ─ gather (partial OK) ─ Bedrock OK ──────► succeeded (Slack summary + audit)
invoked ─ gather ─ Bedrock error/timeout/parse ──► failed    (Slack "unavailable" note + audit)
invoked ─ unexpected exception ──────────────────► failed    (best-effort Slack note + audit; Lambda never re-raises into retry storms — reserved concurrency 1, no retries on the target)
```

## BedrockSummary (model response contract)

Strict JSON expected from the model (contracts/bedrock-prompt.md): `{root_cause: str, confidence: "high"|"medium"|"low", recommended_action: str, evidence: [str]}`. Parse failure ⇒ whole text becomes `root_cause`, `confidence = "low"`, `evidence = []`.

## DevOpsGuruInsightExport (docs artifact)

Files under `docs/` (FR-011):

- `devops-guru-insight.json` — merged output of `describe-insight` + `list-anomalies-for-insight` (insight id, severity, status, start/end, per-anomaly metric details showing ≥ 2 correlated metrics — SC-004).
- `img/*.png` — console screenshots: insight overview, aggregated-metrics timeline, anomalous-metric graphs.
- `devops-guru-insight.md` — narrative linking experiment (hypothesis, fault, window) → insight → correlation evidence.
