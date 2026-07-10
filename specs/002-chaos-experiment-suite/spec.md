# Feature Specification: Hypothesis-Driven Chaos Experiment Suite

**Feature Branch**: `002-chaos-experiment-suite`

**Created**: 2026-07-07

**Status**: Draft

**Input**: User description: "Hypothesis-driven chaos experiment suite. Provide the tooling to inject controlled failures against the stack from feature 001, at two layers: application-level (custom endpoints) and infrastructure-level (AWS Fault Injection Service). A chaos runner script; two AWS FIS experiment templates in Terraform (instance termination, CPU stress) each with a CloudWatch-alarm stop condition and a least-privilege FIS role; and a chaos/experiments.md hypothesis table."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run a guarded application-level fault experiment (Priority: P1)

An operator picks a fault type (error spike, added latency, or CPU burn) and runs a single chaos runner command. The runner starts synthetic load against the platform, injects the chosen fault against the application's chaos endpoints, holds the fault for a configurable duration, then automatically resets the application to normal. Throughout, the operator watches the matching Golden Signal panel on the dashboard move and then return to baseline.

**Why this priority**: This is the most-used, lowest-blast-radius validation path and the fastest way to prove the observability stack reacts to a fault and recovers. It is fully self-contained (needs only feature 001's app + dashboard + load generator) and delivers immediate value as a repeatable demo, so it is the MVP.

**Independent Test**: With the platform from feature 001 deployed, run the runner for the error-spike fault at a chosen rate and duration. Confirm the dashboard's error-rate panel rises above the target threshold during the hold window and returns to approximately zero after the automatic reset — with no manual endpoint calls.

**Acceptance Scenarios**:

1. **Given** the platform is deployed and reachable, **When** the operator runs the error-spike experiment with a 5-minute hold, **Then** load starts, the error-rate panel rises above 5% within one dashboard refresh, stays elevated for the hold window, and returns to ~0% after the runner performs its automatic reset.
2. **Given** a latency experiment is chosen, **When** the runner injects the configured added delay, **Then** the latency panel (p95/p99) rises for the hold window and returns to baseline after reset.
3. **Given** a CPU-burn experiment is chosen, **When** the runner injects the CPU fault, **Then** the saturation (CPU %) panel rises for the hold window and returns to baseline after reset.
4. **Given** any experiment is interrupted (operator aborts, or the runner errors mid-hold), **When** the runner exits, **Then** it still issues the reset so the application is not left in a faulted state.

---

### User Story 2 - Prove platform self-healing via infrastructure fault injection (Priority: P2)

An operator launches the AWS Fault Injection Service instance-termination experiment, defined entirely as code, which terminates one randomly chosen traffic-serving instance selected by project tag. The operator observes the platform's auto-scaling replace the terminated instance and the load balancer route around it, with no sustained elevation of load-balancer 5xx errors — demonstrating that platform-level ("Tier 0") self-healing works without human intervention.

**Why this priority**: This validates the resilience claim that later remediation features build on. It depends on the infrastructure fault-injection tooling and stop-condition guardrails being in place, so it follows the application-level MVP.

**Independent Test**: Start the load generator, launch the instance-termination experiment, and confirm the auto-scaling group returns to its desired healthy instance count and the load-balancer 5xx rate shows at most a brief transient (no sustained elevation) — all triggered from code with no console steps.

**Acceptance Scenarios**:

1. **Given** the platform is running at its desired instance count with steady traffic, **When** the instance-termination experiment runs, **Then** exactly one tag-matched instance is terminated, the auto-scaling group launches a replacement, and the platform returns to its desired healthy count.
2. **Given** the instance-termination experiment is running, **When** the load-balancer 5xx rate exceeds the configured hard ceiling, **Then** the experiment automatically stops on its CloudWatch-alarm stop condition and no further faults are applied.
3. **Given** the experiment completes normally, **When** the operator reviews the dashboard, **Then** 5xx error rate shows no sustained elevation beyond a brief transient during instance replacement.

---

### User Story 3 - Drive saturation via infrastructure CPU stress (Priority: P3)

An operator launches the AWS Fault Injection Service CPU-stress experiment, defined as code, which runs a CPU-stress workload on tag-matched traffic-serving instances to drive them toward saturation. The operator observes the saturation Golden Signal rise on the dashboard, bounded by the same stop-condition guardrail.

**Why this priority**: It extends infrastructure-level fault coverage to the saturation signal, providing a realistic pressure test for later saturation-driven remediation, but it is not required to demonstrate the core healing claim (US2) or the MVP (US1).

**Independent Test**: With the load generator running, launch the CPU-stress experiment and confirm the CPU % panel rises during the experiment window and the experiment stops itself if the 5xx ceiling is breached.

**Acceptance Scenarios**:

1. **Given** the platform is running with steady traffic, **When** the CPU-stress experiment runs against tag-matched instances, **Then** the saturation (CPU %) panel rises during the experiment window.
2. **Given** the CPU-stress experiment is running, **When** the load-balancer 5xx rate exceeds the configured hard ceiling, **Then** the experiment automatically stops on its stop condition.
3. **Given** the experiment window ends, **When** the stress workload terminates, **Then** CPU % returns toward baseline without operator intervention.

---

### Edge Cases

- **Interrupted application experiment**: If the runner is killed or errors during the hold window, it MUST still leave the application in a reset (non-faulted) state — the reset is guaranteed on exit, not only on the happy path.
- **Platform unreachable at start**: If the runner cannot reach the application (or the load generator cannot start), it MUST fail fast with a clear message and MUST NOT report a successful experiment.
- **Stop condition already breached**: If the load-balancer 5xx rate is already above the hard ceiling when an infrastructure experiment starts, the experiment MUST NOT proceed / MUST stop immediately rather than compounding an existing outage.
- **Instance termination at minimum healthy count**: Terminating the single healthy instance must still be observable; the platform is expected to relaunch to its desired count. The runner/experiment must not assume more than the minimum was running.
- **Concurrent experiments**: Running two experiments at once could confound results and stack blast radius; the suite treats experiments as run one at a time and does not guarantee correct behavior for overlapping runs.
- **Reset when no fault is active**: Issuing a reset with no active fault MUST be a safe no-op.
- **Invalid runner parameters** (unknown fault type, non-positive duration, error rate outside 0–1): the runner MUST reject them before starting load or injecting any fault.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The suite MUST provide a chaos runner (invoked as code / a single command) that, for a chosen application-level fault, performs this sequence: start the load generator, inject the fault against the application's chaos endpoints, hold the fault for a configurable duration, then reset the application to normal.
- **FR-002**: The runner MUST support at least three application-level fault types: error spike, added latency, and CPU burn, each mapped to the corresponding chaos endpoint from feature 001.
- **FR-003**: The runner MUST accept a configurable hold duration and the fault-specific magnitude (e.g., error rate, delay amount, burn duration), and MUST validate these before starting load or injecting a fault.
- **FR-004**: The runner MUST guarantee a reset of application fault state on exit, including when the run is interrupted or errors during the hold window.
- **FR-005**: The runner MUST fail fast with a clear message if the application is unreachable or the load generator cannot be started, and MUST NOT report success in that case.
- **FR-006**: The suite MUST define two AWS Fault Injection Service experiment templates entirely as infrastructure-as-code (no console-created experiments): (a) instance termination and (b) CPU stress.
- **FR-007**: The instance-termination experiment MUST terminate exactly one traffic-serving instance selected at random from instances matching the project tag, to exercise platform-level (Tier 0) self-healing by the auto-scaling group and load balancer.
- **FR-008**: The CPU-stress experiment MUST run a CPU-stress workload on tag-matched traffic-serving instances via the managed instance action (no manual SSH/console), to drive the saturation signal.
- **FR-009**: Both infrastructure experiments MUST target instances by the project tag only (tag-scoped blast radius); they MUST NOT be able to affect resources outside this project's tag boundary.
- **FR-010**: Every infrastructure experiment template MUST carry a CloudWatch-alarm stop condition that aborts the experiment when the load-balancer 5xx rate exceeds a configured hard ceiling.
- **FR-011**: The infrastructure experiments MUST run under a dedicated least-privilege fault-injection role scoped to the project tag; any wildcard resource permission MUST carry a justifying comment.
- **FR-012**: All experiments (application-level and infrastructure-level) MUST be runnable entirely from code with no manual console steps.
- **FR-013**: The suite MUST include a `chaos/experiments.md` document containing a hypothesis table with columns: experiment, tool, hypothesis, expected healing tier, and observed result — where the observed-result column is filled in after runs.
- **FR-014**: Each experiment MUST have a stated hypothesis, injected fault, blast radius, and abort condition recorded before it is run (hypothesis-driven; no unbounded random fault injection).
- **FR-015**: The application-level fault experiments MUST NOT affect the application's health or chaos control routes — faults apply only to normal traffic-serving behavior.
- **FR-016**: The suite MUST NOT require any hand-created AWS resources; the fault-injection templates, role, and stop-condition alarm MUST be provisioned and destroyable through the project's single infrastructure lifecycle.

### Key Entities *(include if feature involves data)*

- **Chaos experiment**: A defined, hypothesis-driven fault scenario — its fault type, magnitude/target, blast radius, hold/duration, abort condition, expected healing tier, and (after a run) observed result.
- **Chaos runner**: The operator-facing tool that orchestrates an application-level experiment: load start → fault inject → hold → guaranteed reset.
- **Infrastructure experiment template**: A code-defined AWS Fault Injection Service experiment (instance termination or CPU stress) with its tag-scoped target, action, stop condition, and role.
- **Stop condition**: The CloudWatch-alarm guardrail (load-balancer 5xx rate above a hard ceiling) that aborts an infrastructure experiment.
- **Healing tier**: The level of the system expected to absorb/recover from a fault (e.g., Tier 0 = platform-level self-healing by the auto-scaling group and load balancer, no human or higher-level remediation involved).
- **Hypothesis table**: The `experiments.md` record mapping each experiment to its tool, hypothesis, expected healing tier, and observed result.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Running the error-spike experiment moves the dashboard's error-rate panel above 5% during the hold window and back to approximately 0% after the automatic reset, within one dashboard refresh cycle in each direction.
- **SC-002**: Running the instance-termination experiment results in the auto-scaling group replacing the terminated instance and returning to its desired healthy instance count, with no sustained load-balancer 5xx elevation (at most a brief transient) — i.e., Tier 0 healing is observed.
- **SC-003**: Every experiment in the suite can be started and completed entirely from code, with zero manual AWS console steps required to run any of them.
- **SC-004**: Each infrastructure experiment automatically aborts when the load-balancer 5xx rate exceeds the configured hard ceiling, demonstrated by deliberately breaching the ceiling and observing the experiment stop.
- **SC-005**: An interrupted application-level experiment always leaves the application in a non-faulted state (verified by checking the app returns to baseline behavior after an aborted run).
- **SC-006**: `chaos/experiments.md` lists every experiment in the suite with its hypothesis, tool, and expected healing tier before runs, and its observed-result column is populated after the acceptance runs.

## Assumptions

- The feature 001 baseline platform (load-balanced FastAPI app with chaos endpoints, Golden Signals dashboard, load generator, project tagging) is deployed and reachable; this feature builds directly on it.
- The application chaos endpoints and reset endpoint from feature 001 are the injection/cleanup mechanism for application-level faults; this feature adds orchestration, not new app endpoints.
- The project tag key used to scope fault-injection targets and the least-privilege role is the same project tag already applied to all resources in feature 001.
- The hard-ceiling 5xx rate for the stop condition is a configurable value; a conservative default (well above the 5% demo threshold but low enough to prevent a sustained outage, e.g., in the ~20–50% range) is chosen and documented, and can be tuned per run.
- Experiments are run one at a time; the suite does not support or guarantee correct behavior for concurrent/overlapping experiments.
- The saturation signal used to observe CPU stress is the CPU % Golden Signal already provisioned in feature 001.
- "Tier 0" healing denotes platform-level recovery by the auto-scaling group and load balancer alone, distinct from any application restart or higher-level automated remediation introduced in later features.
- The load generator is the k6-based generator from feature 001, run from the operator machine.
