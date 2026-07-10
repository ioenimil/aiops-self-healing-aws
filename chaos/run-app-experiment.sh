#!/usr/bin/env bash
# Application-level chaos experiment runner (feature 002, US1).
#
# Usage:
#   export APP_URL=http://<alb-dns>
#   chaos/run-app-experiment.sh <fault-type> <magnitude> [--hold <seconds>]
#
#   fault-type   error-spike | latency | cpu
#   magnitude    error-spike: 0..1 (rate); latency: 0..30000 (ms); cpu: 0..300 (s)
#   --hold       seconds to hold the fault before reset (default 300)
#
# Env: APP_URL (required), LOOP (optional, default 1 — repeat the fault POST to
# cover a desired>1 fleet).
#
# Exit codes: 0 success; 2 invalid usage/args; 3 app unreachable / missing
# dependency. Reset is trap-guaranteed on ANY exit after the trap is armed.
set -u -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
K6_SCRIPT="${REPO_ROOT}/loadgen/steady-traffic.js"

usage() {
  sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

die_usage() {
  echo "ERROR: $*" >&2
  usage >&2
  exit 2
}

# ---------- argument parsing (FR-003) ----------
[[ $# -ge 2 ]] || die_usage "expected <fault-type> <magnitude> [--hold <seconds>]"

FAULT_TYPE="$1"
MAGNITUDE="$2"
shift 2
HOLD=300

while [[ $# -gt 0 ]]; do
  case "$1" in
    --hold)
      [[ $# -ge 2 ]] || die_usage "--hold requires a value"
      HOLD="$2"
      shift 2
      ;;
    *)
      die_usage "unknown argument: $1"
      ;;
  esac
done

LOOP="${LOOP:-1}"

is_number() { [[ "$1" =~ ^[0-9]+([.][0-9]+)?$ ]]; }
# Numeric comparison that handles decimals (bash arithmetic is integer-only).
le() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a <= b) }'; }

case "${FAULT_TYPE}" in
  error-spike)
    ENDPOINT="/chaos/errors"
    PARAM="rate"
    if ! { is_number "${MAGNITUDE}" && le 0 "${MAGNITUDE}" && le "${MAGNITUDE}" 1; }; then
      die_usage "error-spike magnitude must be a rate in 0..1 (got '${MAGNITUDE}')"
    fi
    ;;
  latency)
    ENDPOINT="/chaos/latency"
    PARAM="ms"
    if ! { is_number "${MAGNITUDE}" && le 0 "${MAGNITUDE}" && le "${MAGNITUDE}" 30000; }; then
      die_usage "latency magnitude must be milliseconds in 0..30000 (got '${MAGNITUDE}')"
    fi
    ;;
  cpu)
    ENDPOINT="/chaos/cpu"
    PARAM="seconds"
    if ! { is_number "${MAGNITUDE}" && le 0 "${MAGNITUDE}" && le "${MAGNITUDE}" 300; }; then
      die_usage "cpu magnitude must be seconds in 0..300 (got '${MAGNITUDE}')"
    fi
    ;;
  *)
    die_usage "fault-type must be one of: error-spike | latency | cpu (got '${FAULT_TYPE}')"
    ;;
esac

[[ "${HOLD}" =~ ^[0-9]+$ && "${HOLD}" -gt 0 ]] \
  || die_usage "--hold must be an integer > 0 (got '${HOLD}')"
[[ "${LOOP}" =~ ^[0-9]+$ && "${LOOP}" -gt 0 ]] \
  || die_usage "LOOP must be an integer > 0 (got '${LOOP}')"

# ---------- preflight (FR-005): fail fast, no load, no fault ----------
[[ -n "${APP_URL:-}" ]] || { echo "ERROR: APP_URL env var is required (e.g. http://<alb-dns>)" >&2; exit 3; }
APP_URL="${APP_URL%/}"

for dep in k6 curl; do
  command -v "${dep}" >/dev/null 2>&1 \
    || { echo "ERROR: required dependency '${dep}' not found on PATH" >&2; exit 3; }
done

[[ -f "${K6_SCRIPT}" ]] \
  || { echo "ERROR: k6 script not found: ${K6_SCRIPT}" >&2; exit 3; }

if ! curl -fsS --max-time 10 "${APP_URL}/health" >/dev/null; then
  echo "ERROR: preflight failed — GET ${APP_URL}/health is not healthy" >&2
  exit 3
fi
echo "Preflight OK: ${APP_URL}/health healthy, k6 + curl present."

# ---------- trap-guaranteed reset (FR-004) ----------
# Armed BEFORE load starts and BEFORE the fault is injected, so reset + load
# teardown are guaranteed on Ctrl-C, error, or normal exit. Reset with no
# active fault is a safe no-op app-side.
K6_PID=""
# shellcheck disable=SC2317  # invoked indirectly via trap
cleanup() {
  status=$?
  trap - EXIT INT TERM
  echo ""
  echo "Cleanup: resetting all chaos faults..."
  curl -fsS --max-time 10 -X POST "${APP_URL}/chaos/reset" >/dev/null 2>&1 \
    && echo "Cleanup: POST /chaos/reset OK" \
    || echo "WARNING: POST /chaos/reset failed — verify manually: curl -X POST ${APP_URL}/chaos/reset" >&2
  if [[ -n "${K6_PID}" ]] && kill -0 "${K6_PID}" 2>/dev/null; then
    kill "${K6_PID}" 2>/dev/null
    wait "${K6_PID}" 2>/dev/null
    echo "Cleanup: stopped k6 (pid ${K6_PID})"
  fi
  exit "${status}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---------- run sequence (FR-001/FR-002) ----------
echo "Starting steady load: k6 run ${K6_SCRIPT} (APP_URL=${APP_URL})"
k6 run -e "APP_URL=${APP_URL}" "${K6_SCRIPT}" &
K6_PID=$!

sleep 2 # let k6 spin up before injecting

# Faults are injected via /chaos/* control endpoints only; the fault surface
# is "/" — never /health or /chaos/* (FR-015, enforced app-side).
# The app takes fault magnitude as a query parameter (app/main.py).
echo "Injecting fault: POST ${APP_URL}${ENDPOINT}?${PARAM}=${MAGNITUDE} (x${LOOP})"
for ((i = 1; i <= LOOP; i++)); do
  curl -fsS --max-time 10 -X POST \
    "${APP_URL}${ENDPOINT}?${PARAM}=${MAGNITUDE}" >/dev/null \
    || { echo "ERROR: fault injection POST ${i}/${LOOP} failed" >&2; exit 1; }
done
echo "Fault active. Holding for ${HOLD}s..."

elapsed=0
while ((elapsed < HOLD)); do
  step=$((HOLD - elapsed < 30 ? HOLD - elapsed : 30))
  sleep "${step}"
  elapsed=$((elapsed + step))
  echo "  hold: ${elapsed}/${HOLD}s"
done

echo "Hold complete — resetting and stopping load."
exit 0
