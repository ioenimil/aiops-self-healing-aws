# Contract: Chaos Runner CLI

Feature `002-chaos-experiment-suite`. Two operator scripts under `chaos/`.
Both are code-only entry points (FR-012, SC-003).

---

## `chaos/run-app-experiment.sh` — application-level runner

**Synopsis**

```bash
export APP_URL=http://<alb-dns>
chaos/run-app-experiment.sh <fault-type> <magnitude> [--hold <seconds>]
```

**Arguments**

| Arg | Required | Values | Notes |
|-----|----------|--------|-------|
| `fault-type` | yes | `error-spike` \| `latency` \| `cpu` | maps to `/chaos/errors`, `/chaos/latency`, `/chaos/cpu` |
| `magnitude` | yes | error-spike: `0..1`; latency: `0..30000` (ms); cpu: `0..300` (s) | validated before any load/inject (FR-003) |
| `--hold <seconds>` | no | integer > 0 | default `300`; time the fault is held before reset |

**Environment**

| Var | Required | Purpose |
|-----|----------|---------|
| `APP_URL` | yes | ALB base URL; preflight `GET /health` must succeed or the runner exits non-zero (FR-005) |
| `LOOP` | no | repeat the fault POST N times to cover a desired>1 fleet (default 1) |

**Behavior (FR-001, FR-004)**

1. Validate args + `APP_URL`; verify `k6` and `curl` are on PATH. Fail fast (exit ≠ 0) with a clear message otherwise — no load, no fault.
2. Preflight `GET $APP_URL/health` → must be healthy.
3. Install an `EXIT` trap that runs `POST /chaos/reset` and kills the k6 child. **The trap is armed before the fault is injected**, so reset is guaranteed on Ctrl-C / error / normal exit.
4. Start `k6 run -e APP_URL=$APP_URL loadgen/steady-traffic.js` in the background; record PID.
5. `POST` the mapped chaos endpoint with the magnitude (looped `LOOP` times).
6. Sleep `hold` seconds (print progress).
7. Normal path: trap fires → reset + stop load; exit 0.

**Exit codes**: `0` success; `2` invalid usage/args; `3` app unreachable / missing dependency. On any non-zero exit the app is still reset (trap).

**Guarantees**
- Never targets `/health` or `/chaos/*` as fault surface (faults hit `/` only, enforced app-side) (FR-015).
- Reset with no active fault is a safe no-op (edge case).

---

## `chaos/run-fis-experiment.sh` — infrastructure-level trigger

**Synopsis**

```bash
chaos/run-fis-experiment.sh <instance-termination | cpu-stress>
```

**Behavior (FR-012, R9)**

1. Resolve the FIS experiment-template id from Terraform output
   (`terraform -chdir=infra output -raw fis_<name>_template_id`).
2. `aws fis start-experiment --experiment-template-id <id>` (region from tf/config).
3. Poll `aws fis get-experiment --id <exp-id>` until state is terminal
   (`completed` | `stopped` | `failed`), printing state transitions.
4. Print final state and, if `stopped`, the stop reason (expected: the
   stop-condition alarm on 5xx > ceiling).

**Exit codes**: `0` experiment reached `completed`; `1` `failed`; `10`
`stopped` by stop condition (distinguishable, since a deliberate abort test —
SC-004 — expects this); `2` bad usage / template id not found.

**Guarantees**
- No console steps: template exists via Terraform; start + poll are CLI (SC-003).
- Blast radius and abort are enforced by the template (tag target + stop
  condition), not by this script.
