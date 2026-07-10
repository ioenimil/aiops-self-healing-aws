#!/usr/bin/env bash
# Infrastructure-level chaos trigger (feature 002, US2/US3).
#
# Usage:
#   chaos/run-fis-experiment.sh <instance-termination | cpu-stress>
#
# Resolves the FIS experiment-template id from Terraform output, starts the
# experiment with the AWS CLI, and polls to a terminal state. No console steps
# (SC-003); blast radius and abort are enforced by the template itself.
#
# Exit codes: 0 completed; 1 failed; 10 stopped by the stop condition;
# 2 bad usage / template id not found / missing dependency.
set -u -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
POLL_INTERVAL="${POLL_INTERVAL:-15}"

usage() {
  echo "Usage: $0 <instance-termination | cpu-stress>" >&2
}

case "${1:-}" in
  instance-termination) OUTPUT_NAME="fis_instance_termination_template_id" ;;
  cpu-stress) OUTPUT_NAME="fis_cpu_stress_template_id" ;;
  *)
    usage
    exit 2
    ;;
esac
EXPERIMENT="$1"

for dep in aws terraform; do
  command -v "${dep}" >/dev/null 2>&1 \
    || { echo "ERROR: required dependency '${dep}' not found on PATH" >&2; exit 2; }
done

TEMPLATE_ID="$(terraform -chdir="${REPO_ROOT}/infra" output -raw "${OUTPUT_NAME}" 2>/dev/null)" || TEMPLATE_ID=""
if [[ -z "${TEMPLATE_ID}" ]]; then
  echo "ERROR: could not resolve Terraform output '${OUTPUT_NAME}' — is the stack applied?" >&2
  exit 2
fi

REGION="$(terraform -chdir="${REPO_ROOT}/infra" output -raw region 2>/dev/null || true)"
AWS_ARGS=()
[[ -n "${REGION}" ]] && AWS_ARGS+=(--region "${REGION}")

echo "Starting FIS experiment '${EXPERIMENT}' (template ${TEMPLATE_ID})..."
EXPERIMENT_ID="$(aws fis start-experiment "${AWS_ARGS[@]+"${AWS_ARGS[@]}"}" \
  --experiment-template-id "${TEMPLATE_ID}" \
  --query 'experiment.id' --output text)" \
  || { echo "ERROR: aws fis start-experiment failed" >&2; exit 1; }
echo "Experiment id: ${EXPERIMENT_ID}"

LAST_STATE=""
while true; do
  read -r STATE REASON < <(aws fis get-experiment "${AWS_ARGS[@]+"${AWS_ARGS[@]}"}" \
    --id "${EXPERIMENT_ID}" \
    --query 'experiment.state.[status, reason]' --output text) \
    || { echo "ERROR: aws fis get-experiment failed" >&2; exit 1; }

  if [[ "${STATE}" != "${LAST_STATE}" ]]; then
    echo "  state: ${STATE}"
    LAST_STATE="${STATE}"
  fi

  case "${STATE}" in
    completed)
      echo "Experiment completed."
      exit 0
      ;;
    failed)
      echo "Experiment FAILED: ${REASON}" >&2
      exit 1
      ;;
    stopped)
      # Deliberate abort tests (SC-004) expect this path — distinguishable code.
      echo "Experiment STOPPED by stop condition: ${REASON}"
      exit 10
      ;;
    *)
      sleep "${POLL_INTERVAL}"
      ;;
  esac
done
