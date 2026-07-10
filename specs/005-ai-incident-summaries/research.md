# Research: AI-Assisted Incident Summaries & Anomaly Insight Capture

All Technical Context unknowns resolved. Decisions below.

## R1 — Placement: dedicated analysis Lambda, parallel EventBridge consumer

**Decision**: A separate `analysis/` Lambda subscribed to the *same* EventBridge alarm-state-change rule as the remediation Lambda (a second target on the existing rule, or a twin rule owned by the analysis module targeting the same pattern).

**Rationale**: FR-004 (fail-open, zero added remediation delay) becomes structural rather than defensive: analysis code cannot delay remediation because it never runs in the remediation invocation. It also keeps the tested `decision.py` ladder untouched and gives analysis its own timeout, memory, and IAM scope.

**Alternatives considered**:
- *Inside the remediation Lambda, after the terminal Slack post*: fewer moving parts, and the summary could ride the primary notification — but any analysis bug/timeout shares the invocation with remediation, and the remediation Lambda's role would need Bedrock + Logs Insights permissions (worse least-privilege). Rejected.
- *Remediation Lambda async-invokes an analysis Lambda*: adds a code change and a failure mode inside remediation for no benefit over a parallel EventBridge target. Rejected.

**Consequence**: The AI summary arrives as a *follow-up* Slack message (spec explicitly permits this), correlated by alarm name + incident window. The analysis Lambda waits briefly (~60–90 s, bounded) before querying, so logs have reached CloudWatch and the remediation Lambda has written the incident item it will enrich.

## R2 — Bedrock model and API

**Decision**: Amazon Nova Lite via the Bedrock **Converse API** (`bedrock-runtime.converse`), model id resolved at deploy time as a Terraform variable, pinned to `eu.amazon.nova-lite-v1:0` in `terraform.tfvars` after checking `aws bedrock list-foundation-models --region eu-west-1`.

**Rationale**: Constitution mandates "a small, cheap Bedrock model." Converse API is model-portable (swapping model ids needs no code change), supports `maxTokens`/`temperature` caps, and returns token usage in the response — which we log for the cost check (SC-005). Nova Lite pricing (~$0.06 per million input tokens, ~$0.24 per million output tokens) puts an ~8 K-in / 500-out incident at well under one US cent (FR-008).

**Alternatives considered**: Anthropic Claude Haiku via Bedrock — originally planned, but Nova Lite was used instead for lower per-token cost within the same "small, cheap model" mandate; constitution amended (v1.0.1) to reflect this. `invoke_model` with raw request bodies — works but model-specific payloads; no benefit over Converse API. A larger model (Sonnet/Nova Pro-class) — better prose, materially higher cost, violates the small/cheap mandate. Rejected.

**Note**: Bedrock model access must be enabled once for the account/region (a console acknowledgement, not a resource) — documented as an operator prerequisite in quickstart, not a Terraform resource.

## R3 — Error-log context via CloudWatch Logs Insights

**Decision**: `StartQuery` on the app's existing CloudWatch log group over `[alarm_time − 15 min, alarm_time]`, query: filter structured JSON logs to `level = "ERROR"` (plus 5xx access-log records), `sort @timestamp desc | limit 50`; poll `GetQueryResults` up to ~30 s at 2 s intervals.

**Rationale**: FR-001 asks for "~last 50 error-level lines". Insights is the right tool for ad-hoc filtered retrieval on structured JSON; the 15-minute window matches the alarm evaluation horizon; the poll budget keeps total analysis time inside the 120 s Lambda timeout.

**Alternatives considered**: `FilterLogEvents` — simpler, but weaker JSON filtering and pagination handling for the same result; spec names Logs Insights. CloudWatch Logs subscription streaming — persistent infra for an on-demand need. Rejected.

**Truncation rule**: each log line clipped to 500 chars, total context bundle clipped to ~24 KB (≈ 8 K tokens) before prompt assembly (FR-008).

## R4 — "Recent scaling/deploy events"

**Decision**: `autoscaling:DescribeScalingActivities` for the app ASG, last hour, top 10 activities (description, cause, start time, status). No deploy-tracking system exists; ASG activities are the deploy/scale signal in this stack (instance refresh + scale in/out all appear there).

**Alternatives considered**: CloudTrail LookupEvents — broader but slow, noisy, and needs wide read permissions. EventBridge archive — extra infra. Rejected.

## R5 — Grounding & hallucination guard (FR-007)

**Decision**: Prompt contract (contracts/bedrock-prompt.md) instructs the model to cite evidence by quoting log fragments/timestamps, to output `confidence: low` and an explicit "no application log evidence found" root-cause statement when the log excerpt is empty, and to answer in ≤ 120 words. The engine additionally short-circuits: if zero error lines AND zero scaling activities were gathered, it prepends "No application log evidence was found for this window." to whatever the model returns (belt-and-braces).

**Response format**: model returns strict JSON `{root_cause, confidence: high|medium|low, recommended_action, evidence: [..]}`; parser falls back to treating the whole text as `root_cause` with `confidence: low` if JSON parsing fails (malformed output ⇒ still usable, never crashes — edge case in spec).

## R6 — Slack delivery & correlation

**Decision**: Follow-up message via the existing incoming webhook (same channel), reusing the colored-attachment style from `remediation/slack.py`: header `🧠 AI analysis — <alarm name>`, fields for incident window/model/confidence, sections for root cause, evidence, recommended action. On analysis failure/skip, post a one-line "🧠 AI analysis unavailable (<reason>)" note (SC-001: no silent omissions). Correlation is by alarm name + detected-at timestamp; if the incident item is found in DynamoDB, its `incident_id` is included.

**Alternatives considered**: Editing/threading the original message — incoming webhooks can't update or thread (no `ts` returned); would require a Slack bot token + `chat.postMessage`, out of scope. Rejected.

## R7 — Audit-record enrichment (FR-006)

**Decision**: Analysis Lambda queries the incidents table for the incident item matching the alarm (same PK scheme as remediation, latest SK within the window) and `UpdateItem`s an `ai_analysis` map: `{status: succeeded|failed|skipped, reason?, model_id, input_tokens, output_tokens, latency_ms, summary?, posted_to_slack: bool, analyzed_at}`. If no incident item exists yet (race: analysis finished before remediation wrote it, unlikely given the R1 delay), analysis retries once after 30 s, then writes a standalone audit item `pk=alarm#<name>, sk=analysis#<ts>` so the outcome is never lost.

## R8 — Kill switch semantics (FR-009)

**Decision**: Analysis reads the same `/selfheal/enabled` SSM parameter at start. A separate `/selfheal/analysis-enabled` parameter (default `true`, created by the analysis module) is checked too, so operators can disable AI analysis alone. Either being `false` ⇒ record `skipped` + Slack "analysis disabled" note is NOT sent (disabled is intentional, not a failure — only the audit record notes it). Global kill switch off ⇒ remediation already posts its "disabled" message; analysis stays quiet.

## R9 — DevOps Guru insight capture

**Decision**: Operator-driven procedure (quickstart): confirm resource collection coverage (`aws devops-guru get-resource-collection`), re-run the feature-002 chaos experiments (error-spike first — 5xx anomalies are high-signal), sustain the fault within experiment guardrails for 20–30 min under k6 load, poll `aws devops-guru list-insights` / `describe-insight` / `list-anomalies-for-insight`, export JSON to `docs/devops-guru-insight.json`, screenshot the console insight view (correlated metrics graph) into `docs/img/`, and write the narrative in `docs/devops-guru-insight.md`. If no insight after two runs, extend baseline time (assumption in spec) and re-attempt with a longer fault window; document failed attempts too.

**Rationale**: DevOps Guru insights cannot be forced or created via API; only observed. Baselining since feature 001 is assumed sufficient (≥ 2 weeks recommended by AWS; the lab's timeline satisfies this).

## R10 — Cost bound verification (SC-005)

**Decision**: The analysis Lambda logs `input_tokens`/`output_tokens` from the Converse response and stores them in `ai_analysis`. Quickstart includes the arithmetic check: tokens × published Haiku prices ⇒ must be < $0.05/incident (target ≪ $0.01). Lambda itself: 120 s × 256 MB is fractions of a cent and free-tier eligible. Logs Insights: ~$0.005/GB scanned, negligible at lab volume.
