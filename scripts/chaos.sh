#!/usr/bin/env bash
# Convenience curl wrappers for the chaos endpoints (contracts/app-api.md).
#
# Usage:
#   export APP_URL=http://<alb-dns>
#   ./scripts/chaos.sh errors 0.5      # inject ~50% 5xx on GET /
#   ./scripts/chaos.sh latency 1500    # add 1500ms delay to GET /
#   ./scripts/chaos.sh cpu 120         # burn CPU for 120s
#   ./scripts/chaos.sh reset           # clear all fault state
#   ./scripts/chaos.sh status          # curl / and /health once
#
# With desired>1, a single POST hits one instance only. Set LOOP=<n> to repeat
# a fault POST n times so it is likely to land on every instance behind the ALB.
set -euo pipefail

: "${APP_URL:?set APP_URL to the ALB base URL, e.g. http://my-alb-123.eu-west-1.elb.amazonaws.com}"
LOOP="${LOOP:-1}"

post() {
  local path="$1"
  for _ in $(seq 1 "$LOOP"); do
    curl -sS -X POST "${APP_URL}${path}" -w '\n'
  done
}

cmd="${1:-status}"
case "$cmd" in
  errors)  post "/chaos/errors?rate=${2:?usage: errors <rate 0..1>}" ;;
  latency) post "/chaos/latency?ms=${2:?usage: latency <ms 0..30000>}" ;;
  cpu)     post "/chaos/cpu?seconds=${2:?usage: cpu <seconds 0..300>}" ;;
  reset)   post "/chaos/reset" ;;
  status)
    echo "GET /";       curl -sS "${APP_URL}/" -w '\n'
    echo "GET /health"; curl -sS "${APP_URL}/health" -w '\n'
    ;;
  *)
    echo "unknown command: $cmd (errors|latency|cpu|reset|status)" >&2
    exit 2
    ;;
esac
