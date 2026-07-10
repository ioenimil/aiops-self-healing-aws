# Contract: Slack AI-Summary Messages

Delivered via the existing incoming webhook (same channel as remediation messages), colored-attachment style matching `remediation/slack.py`. Always a **follow-up** message (webhooks cannot thread/edit — research.md R6). Correlation: alarm name + incident id (when resolved from DynamoDB) + detected window.

## Message 1: `ai_summary` (analysis succeeded)

- Attachment color: `#6f42c1` (distinct from good/warning/danger remediation colors)
- Header: `🧠 AI analysis — {alarm_name}`
- Fields section: `Incident: {incident_id|unknown}`, `Confidence: {confidence}`, `Model: {model_id}`, `Analyzed: {analyzed_at}`
- Section `*Probable root cause:*\n{root_cause}`
- Section `*Evidence:*\n• {evidence lines, each clipped to 200 chars}` (omitted when empty)
- Section `*Recommended action:*\n{recommended_action}` (omitted when empty)

## Message 2: `ai_unavailable` (analysis failed)

- Attachment color: `warning`
- Header: `🧠 AI analysis unavailable — {alarm_name}`
- Fields: `Incident: {incident_id|unknown}`, `Reason: {reason}` (e.g. `bedrock_timeout`, `model_access_denied`, `empty_response`)
- Section: `Remediation was not affected; see the incident messages above.`

## No message cases

- `status=skipped` (kill switch or analysis switch off): audit record only — intentional disablement is not a failure (research.md R8). SC-001 is satisfied because the remediation pipeline itself already announces the disabled state.

## Builder registry

`analysis/slack.py` exposes `build_payload(kind, data)` with kinds `ai_summary` / `ai_unavailable`, and `post(webhook_url, payload) -> bool` with identical never-raise semantics to `remediation/slack.py::post`.
