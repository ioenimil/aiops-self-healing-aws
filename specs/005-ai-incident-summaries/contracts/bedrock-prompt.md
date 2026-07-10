# Contract: Bedrock Prompt & Response

## Invocation

`bedrock-runtime.converse`, model `BEDROCK_MODEL_ID` (Amazon Nova Lite, eu-west-1), `inferenceConfig: {maxTokens: 500, temperature: 0.2}`. Single user message; system prompt fixed. Total input capped ≈ 8 K tokens (context bundle pre-truncated to ~24 KB — research.md R3).

## System prompt (fixed)

```
You are an SRE incident analyst. You are given evidence from a single AWS
incident: a CloudWatch alarm, recent error-level application logs, and
recent Auto Scaling activity. Determine the probable root cause.

Rules:
- Base your analysis ONLY on the supplied evidence; quote short log
  fragments or timestamps as evidence. Never invent log lines.
- If the log excerpt is empty or irrelevant, say plainly that no
  application log evidence was found and set confidence to "low".
- Be concise: root_cause <= 120 words, suitable for a Slack message.
- Respond with ONLY a JSON object, no markdown fences:
  {"root_cause": str, "confidence": "high"|"medium"|"low",
   "recommended_action": str, "evidence": [str, ...]}
```

## User message (assembled)

```
## Alarm
name: {alarm_name}
description: {alarm_description}
reason: {alarm_reason}
state_changed_at: {state_changed_at}

## Error logs (last {n} error-level lines, newest first; empty if none)
{timestamp} {message}
...

## Scaling activity (last hour; empty if none)
{start_time} [{status}] {description} — {cause}
...

## Gathering caveats
{gather_errors or "none"}
```

## Response contract

Expected: strict JSON `{root_cause, confidence, recommended_action, evidence}`.

Parser behavior:
- Strip accidental markdown fences before `json.loads`.
- `confidence` outside the enum ⇒ coerce to `low`.
- JSON parse failure ⇒ entire text (clipped to 1200 chars) becomes `root_cause`, `confidence="low"`, `recommended_action=""`, `evidence=[]`. Never raises.
- Empty/whitespace response ⇒ treated as Bedrock failure (`status=failed, reason=empty_response`).

## Budget

- Client read timeout 30 s; one attempt, no retries (fail ⇒ "unavailable" note).
- Cost per call at Nova Lite pricing with 8 K in / 500 out: < $0.01 (SC-005 arithmetic in quickstart). `usage.inputTokens/outputTokens` from the response are persisted to `ai_analysis`.
