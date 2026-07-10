# Contract: Demo Application HTTP API

All endpoints are served behind the ALB on HTTP :80. Chaos endpoints are unauthenticated (lab assumption, see spec).

## GET /

Normal traffic endpoint — subject to injected faults.

- **200 OK** `{"message": "ok", "instance_id": "<i-...>"}` — normal case; delayed by `latency_ms` if set.
- **500 Internal Server Error** `{"detail": "chaos: injected error"}` — returned for approximately `error_rate` fraction of requests.

## GET /health

ALB health check target. **Never affected by chaos faults.**

- **200 OK** `{"status": "healthy", "instance_id": "<i-...>"}` — always, while the process is alive.

## POST /chaos/errors?rate={float}

Set the injected error fraction for `/`.

- Query param `rate`: required float, `0.0 ≤ rate ≤ 1.0`.
- **200 OK** `{"error_rate": 0.5}` — new state echoed.
- **422 Unprocessable Entity** — missing, non-numeric, or out-of-range `rate`; state unchanged.

## POST /chaos/latency?ms={int}

Set fixed response delay for `/`.

- Query param `ms`: required int, `0 ≤ ms ≤ 30000`.
- **200 OK** `{"latency_ms": 2000}`
- **422** — invalid/out-of-range; state unchanged.

## POST /chaos/cpu?seconds={int}

Start a CPU-burn thread for the given duration.

- Query param `seconds`: required int, `0 ≤ seconds ≤ 300`.
- **200 OK** `{"cpu_burn_seconds": 60, "burning_until": "<ISO-8601>"}`
- **422** — invalid/out-of-range; no thread started.
- Calling again while burning replaces the deadline.

## POST /chaos/reset

Clear all fault state on **this instance**.

- **200 OK** `{"error_rate": 0.0, "latency_ms": 0, "cpu_burning": false}`

## Cross-cutting

- Chaos state is per-instance and in-memory; with 2 instances behind the ALB, a chaos POST lands on one instance only. (Lab default is desired=1, so this is mostly moot; scripts/chaos.sh may loop if needed.)
- Every request (including chaos and health) produces one RequestLogEntry JSON line (see [data-model.md](../data-model.md)).
