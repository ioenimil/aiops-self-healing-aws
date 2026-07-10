# Feature Specification: Baseline Platform with Golden Signal Observability

**Feature Branch**: `001-baseline-golden-signals`

**Created**: 2026-07-06

**Status**: Draft

**Input**: User description: "Baseline platform with Golden Signal observability — a demo web application running highly available behind a load balancer, fully deployed from infrastructure-as-code, observable on the four Golden Signals (latency, traffic, errors, saturation), with controllable chaos-injection endpoints, a pre-provisioned dashboard, a load generator, and anomaly-detection baselining enabled from day one."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Deploy the whole platform from code (Priority: P1)

An operator checks out the repository, runs a single provisioning command from a clean cloud account, and within a bounded time has the complete environment running: the demo application serving traffic behind a load balancer, the dashboarding instance up, and all monitoring wired. A single teardown command removes every resource the platform created.

**Why this priority**: Everything else in the project (observability, chaos, later remediation features) depends on a reproducible, disposable environment. Without this, no other story is testable or demoable.

**Independent Test**: From a clean account, run the provisioning command, confirm the application answers on its public endpoint and reports healthy; run the teardown command and confirm no platform resources remain.

**Acceptance Scenarios**:

1. **Given** a clean cloud account and the repository, **When** the operator runs the single provisioning command, **Then** all platform components come up without manual console steps and the application responds successfully on its public URL.
2. **Given** a fully provisioned platform, **When** the operator runs the single teardown command, **Then** all resources created by the platform are removed.
3. **Given** the platform is running, **When** the single application instance becomes unhealthy, **Then** the platform automatically replaces it and traffic is served again without operator action.

---

### User Story 2 - Observe the four Golden Signals live (Priority: P2)

An operator opens the pre-provisioned dashboard and, with synthetic traffic flowing from the load-generation script, sees live data for all four Golden Signals: latency (p50/p95/p99), traffic (request count), errors (5xx rate as a percentage of requests), and saturation (CPU % and memory %).

**Why this priority**: The Golden Signals are the foundation the entire self-healing pipeline will be built on; the platform is not useful until the signals are visibly measured and trusted.

**Independent Test**: Start the load generator against the deployed application, open the dashboard, and confirm all listed panels show fresh, non-empty data within 5 minutes.

**Acceptance Scenarios**:

1. **Given** the platform is deployed and the load generator is running, **When** the operator opens the dashboard, **Then** latency p50/p95/p99, request count, 5xx error rate, CPU %, and memory % panels all show live data within 5 minutes.
2. **Given** the dashboard is loaded, **Then** the error panel shows a *rate* (percentage of requests) rather than a raw count, and latency/traffic/error data reflects what the load balancer measured at the target level.
3. **Given** the platform is freshly deployed, **When** the operator opens the dashboarding tool, **Then** the data source and dashboard already exist without any manual dashboard setup.

---

### User Story 3 - Inject controllable faults and see them in the signals (Priority: P3)

An operator calls the application's chaos-injection endpoints to make a fraction of requests fail, add response delay, or burn CPU, and watches the corresponding dashboard panels move. A reset endpoint returns the application to normal behavior.

**Why this priority**: Chaos injection is the demo-and-validation mechanism for every later feature (alerting, remediation). It only matters once deployment (P1) and observability (P2) exist.

**Independent Test**: With the load generator running, set the error-injection rate to 0.5, observe the error-rate panel rise visibly, then call reset and observe it return to baseline.

**Acceptance Scenarios**:

1. **Given** steady synthetic traffic, **When** the operator sets error injection to rate 0.5, **Then** roughly half of requests fail with server errors and the dashboard's error-rate panel visibly rises.
2. **Given** steady synthetic traffic, **When** the operator injects a fixed response delay, **Then** the latency percentile panels visibly rise.
3. **Given** steady synthetic traffic, **When** the operator triggers a CPU burn for a set duration, **Then** the CPU % panel visibly rises for that duration.
4. **Given** any combination of active faults, **When** the operator calls the reset endpoint, **Then** all faults clear and the signals return to baseline.
5. **Given** an instance is replaced or restarted, **Then** any previously injected fault state is gone (fault state lives in memory per instance, not persisted).

---

### User Story 4 - Anomaly-detection baselining starts on day one (Priority: P4)

The managed anomaly-detection service is enabled at first deployment, scoped only to this platform's resources, so that by the time later features need anomaly insights, it has accumulated days of behavioral baseline.

**Why this priority**: It delivers no visible value in this feature, but skipping it now delays later features by the multi-day baseline period; enabling it is cheap and required from feature 001.

**Independent Test**: After provisioning, confirm the anomaly-detection service is active and its coverage includes this platform's resources and nothing outside the platform's boundary.

**Acceptance Scenarios**:

1. **Given** a fresh provisioning run, **When** the operator inspects the anomaly-detection service, **Then** it is enabled and scoped to this stack's resources only, not the whole account.

---

### Edge Cases

- Chaos endpoints receive out-of-range or malformed parameters (e.g., error rate above 1 or negative delay): the request is rejected with a clear client error and no fault state changes.
- The load generator runs while zero traffic-serving instances are healthy: the load balancer returns errors, and those errors are visible in the error-rate panel rather than silently missing.
- The instance count scales from one to two: both instances report metrics, and dashboard signals aggregate correctly rather than showing only one instance.
- CPU burn is triggered for a long duration on the only instance: the health endpoint must keep responding so the instance is not needlessly replaced by the health check (the burn is a saturation demo, not a self-kill).
- Error-rate math when request count is briefly zero: the error-rate panel must not display misleading values (division by zero handled by the dashboard/metric layer).
- Teardown while the load generator is still running: teardown still completes; the generator simply starts failing to connect.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The demo application MUST expose a normal endpoint at `/` returning a successful response, and a health endpoint at `/health` used by the platform's health checks.
- **FR-002**: The application MUST expose chaos-injection admin endpoints: `POST /chaos/errors?rate=<0..1>` (that fraction of subsequent requests to `/` return HTTP 500), `POST /chaos/latency?ms=<n>` (inject fixed delay), `POST /chaos/cpu?seconds=<n>` (spin a CPU-burn thread for n seconds), and `POST /chaos/reset` (clear all fault state).
- **FR-003**: Chaos endpoints MUST validate parameters (rate within 0–1, non-negative durations) and reject invalid input without changing fault state.
- **FR-004**: Chaos fault state MUST be held in memory per application instance and MUST NOT survive instance restart or replacement.
- **FR-005**: The application MUST emit structured JSON logs (per-request entries including at least timestamp, path, status, and duration) shipped to a centralized log group.
- **FR-006**: The application MUST run as an auto-scaling group of instances (desired 1, maximum 2) behind a load balancer that health-checks `/health` and automatically replaces unhealthy instances.
- **FR-007**: The platform MUST collect instance memory utilization metrics via an agent (CPU utilization is provided natively).
- **FR-008**: A dedicated dashboarding instance MUST be provisioned separately from the application instances, with the cloud metrics data source pre-configured at deploy time.
- **FR-009**: A dashboard MUST be provisioned as code showing: latency p50/p95/p99, request count, 5xx error rate computed via metric math as (5xx count / request count × 100), CPU %, and memory %.
- **FR-010**: Latency, traffic, and error panels MUST be driven by the load balancer's target-level metrics as the source of truth.
- **FR-011**: A load-generation script MUST be provided that produces steady synthetic traffic against the application's public endpoint so all four signals have continuous data.
- **FR-012**: The managed anomaly-detection service MUST be enabled at first deployment and scoped to this stack's resources only.
- **FR-013**: The entire platform MUST be provisioned from infrastructure-as-code with a single apply command from zero, and fully removed with a single destroy command; no manual console steps.
- **FR-014**: All provisioned resources MUST carry the project tag so they are identifiable and destroyable as a unit.

### Key Entities

- **Demo application**: The traffic-serving web service; owns the normal, health, and chaos endpoints and its in-memory fault state.
- **Chaos fault state**: Per-instance, in-memory record of active faults (error rate, injected latency, CPU-burn status); cleared by reset or instance replacement.
- **Golden Signal metrics**: Latency percentiles, request count, 5xx error rate, CPU %, memory % — sourced from the load balancer (target-level) and instance agents.
- **Dashboard**: The provisioned visualization of the Golden Signals, created entirely from code.
- **Load generator**: A script producing steady synthetic traffic to keep all signals populated.
- **Anomaly-detection coverage**: The scoped enrollment of this stack's resources in the managed anomaly-detection service.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: An operator can go from a clean account to a fully running platform with one provisioning command, and back to zero resources with one teardown command, with no manual console steps in either direction.
- **SC-002**: With the load generator running, all four Golden Signals (latency percentiles, request count, error rate, CPU % and memory %) show live data on the dashboard within 5 minutes of starting traffic.
- **SC-003**: Setting error injection to rate 0.5 under steady traffic moves the dashboard's error-rate panel to approximately 50% within one dashboard refresh cycle, and reset returns it to baseline.
- **SC-004**: Injected latency and CPU-burn faults each produce a visible movement in their corresponding panel while active.
- **SC-005**: When an application instance is terminated, the platform restores a healthy serving instance without operator intervention.
- **SC-006**: The anomaly-detection service reports coverage of this stack's resources (and only this stack's resources) immediately after provisioning.

## Assumptions

- This feature includes no alerting, notification, or automated remediation — those are later features; the only "consumer" of the signals here is a human looking at the dashboard.
- Chaos endpoints are unauthenticated for lab simplicity; the platform is a short-lived demo environment, not exposed production infrastructure. Access control for chaos endpoints can be revisited in a later feature.
- The load generator runs from the operator's machine (not deployed cloud-side) against the load balancer's public URL.
- Dashboard access is via the dashboarding instance's public address with its built-in login; no SSO or custom auth in this feature.
- Error injection applies to the normal endpoint `/`, not to `/health`, so injected errors do not cause instance replacement (which would defeat controllable demos).
- Single region, cost-minimal instance sizes, and the technology stack are fixed by the project constitution and are not decisions this spec needs to make.
- The anomaly-detection service needs multiple days of baseline before producing insights; this feature only verifies enablement and scoping, not insight quality.
