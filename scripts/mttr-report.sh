#!/usr/bin/env bash
# MTTR report from the self-healing audit table (feature 003, SC-005).
# Scans <project>-selfheal-incidents and prints each incident's lifecycle;
# for auto_resolved incidents, MTTR = remediated_at - detected_at. The table
# is the only data source — no other inputs.
#
# Usage: scripts/mttr-report.sh [project] [region] [aws-profile]
set -euo pipefail

PROJECT="${1:-aiops-selfheal}"
REGION="${2:-eu-west-1}"
PROFILE="${3:-nsp-sandbox}"
TABLE="${PROJECT}-selfheal-incidents"

command -v jq >/dev/null || { echo "jq is required" >&2; exit 1; }

aws dynamodb scan \
  --table-name "$TABLE" \
  --region "$REGION" \
  --profile "$PROFILE" \
  --output json |
jq -r '
  def val(a): if a == null then "-" else (a.S // a.N // (a.BOOL | tostring)) end;
  def epoch(s): s | sub("Z$"; "+00:00") | sub("\\+00:00$"; "Z") | fromdateiso8601;

  .Items
  | sort_by(.detected_at.S)
  | (["incident_id","detected_at","action","outcome","verified","remediated_at","mttr"]),
    (.[] | [
      val(.incident_id),
      val(.detected_at),
      val(.action),
      val(.outcome),
      val(.verified),
      val(.remediated_at),
      (if (.outcome.S == "auto_resolved" and .remediated_at != null)
       then ((epoch(.remediated_at.S) - epoch(.detected_at.S)) as $s
             | "\($s / 60 | floor)m \($s % 60)s")
       else "-" end)
    ])
  | @tsv' |
column -t -s $'\t'
