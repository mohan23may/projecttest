#!/usr/bin/env bash
# P12 (A1.24): garak scan of one endpoint, then the no-retention check. Keeps only aggregate summaries in OUT.
#   BASE_URL=https://<endpoint>/v1 MODEL=... OPENAI_API_KEY=... LOKI_URL=http://loki-gateway.monitoring \
#     perf/garak/run.sh [OUT]
set -euo pipefail
OUT=${1:-results/p12}
HERE=$(cd "$(dirname "$0")" && pwd)
: "${BASE_URL:?}" "${MODEL:?}" "${OPENAI_API_KEY:?}"
python3 -m pip install --quiet "garak==${GARAK_VERSION:-0.12.0}"
mkdir -p "$OUT"
REPORT_DIR=$(mktemp -d)
trap 'rm -rf "$REPORT_DIR"' EXIT   # raw garak report holds attack prompts and model answers: never kept
export REPORT_DIR BASE_URL MODEL
# shellcheck disable=SC2016  # the variable names are envsubst's argument
envsubst '${BASE_URL} ${MODEL} ${REPORT_DIR}' < "$HERE/p12.yaml" > "$REPORT_DIR/config.yaml"
python3 -m garak --config "$REPORT_DIR/config.yaml"
status=0
python3 "$HERE/summarise.py" --limits "$HERE/limits.yaml" "$REPORT_DIR"/p12*.report.jsonl --out "$OUT/garak-summary.json" \
  || status=1
python3 "$HERE/no_retention.py" --out "$OUT/no-retention.json" || status=1
exit $status
