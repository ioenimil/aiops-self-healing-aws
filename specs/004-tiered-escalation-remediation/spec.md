# Feature Specification: Tiered Escalation & CPU-Saturation Remediation

**Feature Branch**: `004-tiered-escalation-remediation`

**Created**: 2026-07-07

**Status**: Draft

**Input**: User description: "Tiered escalation and CPU-saturation remediation. Extend the pipeline so different failure classes get different automated responses, and unresolved incidents escalate to humans. Saturation path: sustained high CPU triggers remediation via ASG scale-out (desired 1 -> 2) with the same guardrails. Escalation ladder for the error-rate path: restart -> scale-out -> human page with full incident context. Scale-in back to baseline after sustained recovery. Update chaos/experiments.md results for the CPU experiments."

## Clarifications

### Session 2026-07-07

- Q: How does capacity return to baseline after a remediation-driven scale-out? → A: Automated scale-in after a sustained-recovery window (healthy, no open incidents), fully guarded, audited, and notified.
- Q: How does automation re-arm after a human page? → A: Cooldown expiry — automation stays hands-off for the paged target until the cooldown window lapses; a fresh alarm afterwards starts a new incident with a fresh ladder. The kill switch remains the operator's manual override for longer suppression.
- Q: Detection and recovery windows? → A: Saturation = average CPU ≥ 80% sustained ~5 minutes (M-of-N evaluated); sustained recovery for scale-in = 15 minutes healthy with no open incidents.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Automatic scale-out on CPU saturation (Priority: P1)

The application instance suffers sustained CPU saturation (e.g. from a CPU-stress chaos experiment). The platform detects the saturation, and — with all remediation guardrails satisfied — adds a second application instance to absorb the load, verifies the service has recovered, records the incident, and notifies the operations Slack channel. No human intervenes.

**Why this priority**: This is the core new capability — a second failure class (saturation) with its own tailored automated response. Without it there is no "tiered" behavior at all.

**Independent Test**: Run the CPU-stress chaos experiment against the single running instance and observe: saturation detected, capacity increased to two instances, recovery verified, audit record written, Slack success notification sent — all without operator action.

**Acceptance Scenarios**:

1. **Given** the system is healthy at baseline capacity (one instance) and self-healing is enabled, **When** sustained high CPU is detected, **Then** the system scales out to two instances, verifies recovery, writes an audit record identifying the saturation failure class and the scale-out action, and posts a Slack success notification.
2. **Given** the kill switch is disabled, **When** sustained high CPU is detected, **Then** no scale-out occurs, the skip and its reason are recorded in the audit trail, and Slack is notified that automation was suppressed.
3. **Given** a scale-out for the same target happened within the cooldown window, **When** the saturation alarm fires again, **Then** the system does not repeat the scale-out and instead escalates to a human with full incident context.
4. **Given** scale-out completes but the service does not recover within the verification window, **Then** the incident escalates to a human page with full incident context, and the failure is captured in the audit record.

---

### User Story 2 - Escalation ladder for error-rate incidents (Priority: P2)

An error-rate incident fires and the existing restart remediation runs but fails its recovery verification (e.g. the fault is immediately re-applied). Instead of giving up or looping, the system automatically climbs an escalation ladder: it attempts scale-out as a second-tier remediation; if that also fails verification, it pages a human via a high-urgency Slack message containing the full incident context (failure class, actions attempted, timestamps, verification outcomes). Every rung of the ladder is visible in the incident's audit record and the Slack thread.

**Why this priority**: This turns two independent remediations into a coherent incident-resolution policy and guarantees unresolved incidents always reach a human — the "never silently fail" promise.

**Independent Test**: Trigger the error-rate incident and force restart remediation to fail verification (re-apply the fault immediately after restart). Observe restart → scale-out → human page in sequence, each step recorded in the incident record and posted to the Slack thread.

**Acceptance Scenarios**:

1. **Given** an error-rate incident where restart remediation fails recovery verification, **When** the ladder advances, **Then** scale-out is attempted next under the same guardrails, and the incident record shows both attempts with their outcomes.
2. **Given** restart and scale-out have both failed verification for the same incident, **When** the ladder is exhausted, **Then** a high-urgency Slack page is sent containing the full incident context (failure class, every action attempted with timestamps and outcomes, current system state), and the incident is marked as escalated-to-human in the audit trail.
3. **Given** restart remediation succeeds and verification passes, **When** the incident closes, **Then** no further ladder steps run (scale-out and paging are not triggered).

---

### User Story 3 - Return to baseline after recovery (Priority: P3)

After a scale-out remediation, once the system has demonstrably recovered and remained healthy for a sustained period, capacity returns to the single-instance baseline so the lab stays within its cost envelope. The scale-in is recorded and notified like any other automated action.

**Why this priority**: Without it, every saturation incident permanently doubles cost; but the system is functionally self-healing without it, so it ranks below the remediation paths themselves.

**Independent Test**: After a successful scale-out remediation, allow the system to remain healthy past the sustained-recovery threshold and observe capacity return to one instance with an audit record and Slack notification.

**Acceptance Scenarios**:

1. **Given** the system was scaled out by remediation and has remained healthy for the sustained-recovery period, **When** the scale-in condition is met, **Then** capacity returns to baseline, an audit record is written, and Slack is notified — all without operator action.
2. **Given** the system is scaled out and a new incident fires during the recovery observation period, **When** scale-in would otherwise be due, **Then** scale-in does not occur and the recovery clock resets.

---

### User Story 4 - CPU chaos experiment results documented (Priority: P4)

An operator or reviewer reading the chaos experiment catalog finds the CPU-stress experiments updated with actual observed results: hypothesis, what happened end-to-end through the new saturation remediation path, and whether the hypothesis held.

**Why this priority**: Documentation of experiment outcomes is a constitutional requirement (hypothesis-driven chaos) but depends on the remediation paths existing first.

**Independent Test**: Read the experiments document and confirm the CPU experiments have a filled-in results section consistent with an actual run.

**Acceptance Scenarios**:

1. **Given** the CPU-stress experiments have been executed against the deployed system, **When** the experiments document is reviewed, **Then** each CPU experiment records its hypothesis, observed detection/remediation behavior, and hypothesis verdict.

---

### Edge Cases

- Saturation and error-rate incidents fire simultaneously for the same target: guardrails (cooldown/idempotency per target) must prevent conflicting or duplicate concurrent remediations; the second incident escalates rather than double-acting.
- Scale-out is requested when capacity is already at maximum (two instances): the action is a no-op for capacity; the ladder must treat this as "scale-out unavailable" and advance to human paging rather than claiming success.
- CPU saturation alarm fires while the fleet is already scaled out (e.g. during the recovery observation period): cooldown applies; repeated saturation at max capacity escalates to a human.
- The paging notification itself fails to send: the failure must be visible in the audit record; escalation state must not be lost.
- Kill switch is toggled mid-ladder (e.g. between restart failure and scale-out attempt): the next rung must re-check the kill switch and stop, recording why.
- Verification window ends ambiguously (metrics missing rather than clearly healthy/unhealthy): treat as verification failure and advance the ladder rather than closing the incident.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST detect sustained high CPU on the application fleet — average CPU ≥ 80% sustained for approximately 5 minutes (multi-period, M-of-N evaluated) — as a distinct failure class ("saturation"), separate from the existing error-rate failure class.
- **FR-002**: The system MUST select the remediation action by failure class: saturation → scale-out to two instances; error-rate → service restart (existing behavior) as the first rung.
- **FR-003**: Every remediation action in this feature (scale-out, scale-in, and ladder steps) MUST pass the five guards in order: kill-switch check, idempotency/cooldown per target, recovery verification, audit record, and Slack notification on success and failure. Decision logic MUST NOT execute infrastructure changes directly; execution goes through versioned runbooks/automation.
- **FR-004**: For saturation incidents, the system MUST increase application capacity from baseline (one instance) to two instances, then verify recovery before closing the incident.
- **FR-005**: For error-rate incidents where restart remediation fails recovery verification, the system MUST automatically attempt scale-out as the second-tier remediation under the same guardrails.
- **FR-006**: When the final automated tier fails verification (or is blocked by guardrails such as cooldown or already-at-max capacity), the system MUST page a human via a high-urgency Slack message that is visually and semantically distinct from routine notifications.
- **FR-007**: The human page MUST contain full incident context: failure class, triggering signal, every remediation action attempted with timestamps and verification outcomes, and current system state.
- **FR-008**: The incident's audit record MUST capture each ladder step as it happens (action, timestamp, outcome), so the full escalation history of an incident is reconstructable from the audit store.
- **FR-009**: All Slack messages for one incident MUST be correlatable as a single incident narrative (e.g. shared incident identifier), so an operator can follow restart → scale-out → page as one story.
- **FR-010**: After a remediation-driven scale-out, the system MUST automatically return capacity to baseline once the system has remained healthy with no open incidents for the sustained-recovery window (15 minutes), with the scale-in action passing the same guards (kill switch, audit, notification).
- **FR-011**: Scale-in MUST never run while an incident is open or during an active remediation, and a new incident during the recovery observation period MUST reset the recovery clock.
- **FR-012**: The system MUST NOT exceed two application instances under any combination of remediations (cost ceiling).
- **FR-013**: The saturation detection signal MUST be resistant to flapping (sustained condition over multiple evaluation periods, explicit missing-data handling), so brief CPU spikes do not trigger remediation.
- **FR-014**: The chaos experiment catalog MUST be updated with executed results for the CPU-stress experiments: hypothesis, observed end-to-end behavior through the saturation path, and hypothesis verdict.
- **FR-015**: An escalated incident (human-paged) MUST remain recorded in the audit trail as unresolved-by-automation; automation MUST NOT act on that target until the cooldown window lapses. After cooldown expiry, a fresh alarm starts a new incident with a fresh ladder — no manual acknowledgement is required to re-arm automation; the kill switch is the operator's mechanism for suppressing automation longer.

### Key Entities

- **Incident**: A detected problem instance; carries failure class (saturation | error-rate), triggering signal, open/closed/escalated state, and an ordered history of remediation attempts.
- **Failure class**: A category of incident that determines the first remediation rung and the applicable ladder.
- **Escalation ladder**: The ordered list of remediation tiers for a failure class, ending in human paging; each rung is gated by the five guards.
- **Remediation attempt**: One execution of a ladder rung — action taken, timestamps, verification outcome (recovered / not recovered / blocked-by-guardrail).
- **Audit record**: The durable per-incident trail of attempts and outcomes, extended in this feature to represent multi-step ladders.
- **Human page**: A high-urgency notification carrying the full incident context, distinct from routine success/failure notifications.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A CPU-stress experiment on a healthy baseline system results in automatic capacity increase, verified recovery, an audit record, and a Slack notification with zero human actions.
- **SC-002**: With remediation failure forced (fault re-applied after restart), 100% of error-rate incidents walk the full ladder — restart, then scale-out, then human page — with every step present in the incident's audit record and Slack thread.
- **SC-003**: No incident ever ends silently: every incident terminates in either a verified recovery notification or a human page, observable in Slack.
- **SC-004**: An operator reading only the Slack thread and the audit record can reconstruct the complete timeline of any incident (what fired, what was tried, what happened) without consulting logs.
- **SC-005**: The fleet never exceeds two application instances during any experiment, and automatically returns to baseline capacity after sustained recovery with zero human actions.
- **SC-006**: Brief CPU spikes (shorter than the sustained-detection window) trigger no remediation action.

## Assumptions

- Baseline capacity is one application instance and maximum is two, per the project's cost constraints; "scale-out" always means 1 → 2.
- The existing guarded remediation pipeline (kill switch, cooldown/audit store, restart runbook, Slack webhook) from the error-spike feature is deployed and is the foundation this feature extends, not replaces.
- CPU saturation is driven for testing via the existing CPU-stress chaos mechanisms (`/chaos/cpu` endpoint and/or the FIS stress experiment) already defined in the chaos suite.
- Detection/recovery windows (per clarification): saturation = CPU ≥ 80% for ~5 minutes; scale-in after 15 minutes healthy with no open incidents. Exact alarm period/datapoint configuration is fixed at planning time and must remain multi-period and flap-resistant.
- Human paging is delivered through Slack (high-urgency formatted message, e.g. @channel/@here mention) rather than a dedicated paging product (PagerDuty etc.), keeping the lab within its existing notification stack.
- A single Slack channel serves both routine notifications and pages; urgency is conveyed by message formatting/mentions, not separate channels.
- The escalation ladder for the saturation class is: scale-out → human page (no restart rung, since restarting a CPU-saturated service on the same instance does not address saturation).
