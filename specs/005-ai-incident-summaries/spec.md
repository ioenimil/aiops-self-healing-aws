# Feature Specification: AI-Assisted Incident Summaries & Anomaly Insight Capture

**Feature Branch**: `005-ai-incident-summaries`

**Created**: 2026-07-08

**Status**: Draft

**Input**: User description: "AI-assisted incident summaries and anomaly insight capture. Every automated incident notification should include an AI-generated probable root cause, and the project must capture a DevOps Guru insight demonstrating ML anomaly correlation. On alarm trigger, gather context (alarm details, recent error-level application log lines, recent scaling/deploy events), send it to a small/cheap generative model for a probable root cause, confidence, and recommended action, and append that summary to the Slack incident notification. AI failure must never block or delay remediation (fail-open). Re-run chaos experiments with DevOps Guru active and export the resulting insight (JSON + screenshots) into docs/."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - AI Root-Cause Summary in Incident Notifications (Priority: P1)

When a chaos-induced fault trips an alarm and the self-healing pipeline fires, the on-call engineer reading the Slack incident notification sees — in addition to the existing incident timeline — a short AI-generated analysis stating the probable root cause, a confidence level, and a recommended action, grounded in actual evidence from the application's recent error logs.

**Why this priority**: This is the core value of the feature — turning a raw "alarm fired, remediation ran" notification into an actionable diagnosis, cutting the time an engineer spends digging through logs to understand what happened.

**Independent Test**: Inject a known fault (e.g., error-spike chaos endpoint), wait for the alarm and remediation to fire, and verify the resulting Slack message contains a coherent root-cause paragraph that references log evidence consistent with the injected fault.

**Acceptance Scenarios**:

1. **Given** the self-healing pipeline is armed and a chaos fault is injected, **When** the alarm triggers and the incident notification is sent to Slack, **Then** the notification contains both the incident timeline and an AI-generated section stating probable root cause, confidence level, and recommended action.
2. **Given** an incident whose application logs contain error-level entries describing the fault, **When** the AI summary is generated, **Then** the summary references actual evidence from those log lines (not generic boilerplate).
3. **Given** an incident, **When** the AI summary is produced, **Then** it is concise enough to read comfortably inside a single Slack message.

---

### User Story 2 - Remediation Is Never Blocked by Analysis (Priority: P1)

As the operator of the self-healing system, I need the remediation path to behave exactly as it does today even when the AI analysis step is slow, misconfigured, or completely unavailable — remediation acts first; analysis runs in parallel or afterwards and fails open.

**Why this priority**: A diagnostic add-on must never degrade the system it diagnoses. If the AI step could delay or abort remediation, the feature would be a net reliability loss.

**Independent Test**: Disable or break the AI analysis dependency (e.g., revoke model access or force an error), inject a fault, and verify remediation completes on its normal timeline and a Slack notification is still sent (without the AI section or with an explicit "analysis unavailable" note).

**Acceptance Scenarios**:

1. **Given** the AI analysis dependency is unavailable, **When** an alarm triggers, **Then** remediation executes with no added delay and the incident notification is still delivered, noting that AI analysis was unavailable.
2. **Given** the AI analysis takes longer than its time budget, **When** the incident is processed, **Then** the remediation outcome and notification are not held up beyond that budget; the summary is either omitted or delivered as a follow-up.
3. **Given** any error inside the analysis step (context gathering, model call, or formatting), **When** it occurs, **Then** the error is recorded in the incident audit trail but never propagates to the remediation decision path.

---

### User Story 3 - Documented DevOps Guru Anomaly Insight (Priority: P2)

As a reviewer of this lab project, I can open the repository's `docs/` directory and find at least one exported DevOps Guru insight — raw export plus screenshots — captured from a real chaos experiment, demonstrating that the ML anomaly detection correlated the injected fault across multiple metrics.

**Why this priority**: It is the project's evidence artifact for ML-based anomaly correlation, but it depends on DevOps Guru having a baseline and on re-running existing chaos experiments; it can be delivered independently of the AI summary path.

**Independent Test**: Run a chaos experiment with DevOps Guru active, wait for an insight to appear, export it, and verify `docs/` contains the insight data (JSON) and screenshots showing correlated anomalous metrics.

**Acceptance Scenarios**:

1. **Given** DevOps Guru has been baselining the stack since the platform was deployed, **When** a chaos experiment is re-run, **Then** DevOps Guru produces an insight correlating the injected anomaly.
2. **Given** a generated insight, **When** it is exported, **Then** `docs/` contains the insight in machine-readable form (JSON) and human-readable screenshots showing the anomaly correlation across metrics.

---

### Edge Cases

- What happens when the incident's log query returns no error-level lines (e.g., an infrastructure-only fault)? The AI summary must state that no application log evidence was found rather than inventing a cause.
- What happens when the model produces an incoherent, empty, or malformed response? The notification is sent without the AI section (or with an "analysis unavailable" note); remediation is unaffected.
- What happens when multiple alarms fire in a short window (escalation ladder rungs)? Analysis must not multiply cost uncontrollably — each incident gets at most one analysis per notification, respecting existing cooldown/dedup behavior.
- What happens if the log query itself is slow? Context gathering has a bounded time budget; on timeout the analysis proceeds with whatever context was collected or is skipped.
- What happens if DevOps Guru produces no insight after a chaos run? The experiment is re-run with a longer or stronger fault within the experiment's guardrails; the outcome (including a failed attempt) is documented.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: On each qualifying incident (alarm trigger that enters the remediation pipeline), the system MUST gather analysis context consisting of: the alarm details, approximately the last 50 error-level application log lines from around the incident window, and recent scaling/deployment events for the stack.
- **FR-002**: The system MUST submit that context to a generative AI service using a small, low-cost model, requesting a probable root cause, a confidence level, and a recommended action, formatted concisely for a chat notification.
- **FR-003**: The AI-generated summary MUST be included in the Slack incident notification (appended to the existing timeline content, or delivered as an immediate follow-up in the same channel/thread if produced after the primary notification).
- **FR-004**: The analysis step MUST be fail-open: any failure, timeout, or unavailability in context gathering or model invocation MUST NOT block, delay, or alter the remediation actions or the delivery of the primary incident notification.
- **FR-005**: The analysis step MUST operate within a bounded time budget so that an unresponsive dependency cannot hold incident processing open indefinitely.
- **FR-006**: Analysis outcomes (success, failure, or skipped, with reason) MUST be recorded on the incident's audit record.
- **FR-007**: The AI summary MUST be grounded in the supplied evidence: when no relevant log evidence exists, the summary must say so rather than fabricate a cause.
- **FR-008**: Per-incident AI analysis cost MUST be kept to a few US cents at most (short prompt, truncated context, small model, single invocation per incident notification).
- **FR-009**: The kill switch that governs remediation MUST also be honorable for the analysis step, or an equivalent disable mechanism must exist, so operators can turn AI analysis off without touching remediation.
- **FR-010**: The project MUST re-run its chaos experiments with DevOps Guru anomaly detection active and capture at least one resulting insight demonstrating correlation of the injected anomaly across metrics.
- **FR-011**: The captured insight MUST be exported into the repository's `docs/` directory as both machine-readable data (JSON) and screenshots showing the correlated anomalous metrics.
- **FR-012**: All new cloud resources and permissions introduced for analysis MUST follow the project's existing infrastructure-as-code, tagging, and least-privilege conventions.

### Key Entities

- **Incident Analysis**: The AI-generated diagnosis for one incident — probable root cause, confidence level, recommended action, plus metadata (model used, latency, outcome status). Linked to the incident audit record.
- **Analysis Context**: The evidence bundle gathered per incident — alarm details, recent error-level log excerpt (~50 lines), recent scaling/deploy events, with an overall size cap.
- **DevOps Guru Insight Export**: The documented artifact of an ML-detected anomaly — insight identity, severity, time range, correlated metrics/anomalies (JSON) and supporting screenshots, stored under `docs/`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of chaos-induced incident notifications either contain an AI root-cause section or explicitly note that analysis was unavailable — no silent omissions.
- **SC-002**: In a validation run, a chaos-induced incident produces a Slack message containing both the incident timeline and a coherent AI root-cause paragraph that references actual log evidence from the injected fault.
- **SC-003**: With the AI analysis dependency deliberately broken, remediation completes in the same time (within normal variance) as with analysis enabled — zero added delay to the remediation path.
- **SC-004**: The `docs/` directory contains at least one exported DevOps Guru insight (JSON + screenshots) showing the injected anomaly correlated across two or more metrics.
- **SC-005**: Measured AI analysis cost per incident is at most a few US cents (verifiable from provider pricing × observed token usage).
- **SC-006**: An engineer reading only the Slack notification can state the probable root cause of the injected fault without opening any AWS console or log tool.

## Assumptions

- The existing remediation pipeline (features 003/004) — alarm → decision function → Slack notification with timeline, plus DynamoDB audit records — is deployed and is the integration point for the AI summary.
- Whether analysis runs inside the existing remediation function or in a dedicated analysis function is an implementation decision deferred to planning; the spec constrains behavior (fail-open, non-blocking), not placement.
- "Recent scaling/deploy events" means Auto Scaling activity and infrastructure change events for this stack within a recent window (e.g., last hour); no separate deployment-tracking system exists or is required.
- DevOps Guru has been enabled and baselining since feature 001, so it has enough history for chaos re-runs to generate insights; if not, additional baseline time is allowed before the capture task.
- The generative model is accessed through the project's approved AI service in the same region as the stack, per the constitution's technology constraints (Bedrock, a small/cheap model — currently Amazon Nova Lite).
- Slack remains the sole notification channel; a follow-up message in the same channel is an acceptable delivery form when the summary is produced after the primary notification.
- Screenshots for the insight export are captured manually by the operator; only their presence in `docs/` is required, not automation of the capture.
