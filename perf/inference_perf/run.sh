#!/usr/bin/env bash
# P1 / P5 with inference-perf. Substitutes the endpoint into the config and writes reports under OUT.
#   BASE_URL=https://inference.staging.platform.example MODEL=llama-3.1-8b-instruct \
#   TOKENIZER=meta-llama/Llama-3.1-8B-Instruct PROMETHEUS_URL=http://prometheus:9090 \
#   perf/inference_perf/run.sh p1|p5 [OUT]
# For P5 run it with BASE_URL at the InferencePool route and then at the round-robin route; compare the two reports.
set -euo pipefail
TEST=${1:?p1|p5}
OUT=${2:-results/inference-perf-$TEST-${ROUTE:-default}}
HERE=$(cd "$(dirname "$0")" && pwd)
: "${BASE_URL:?}" "${MODEL:?}" "${TOKENIZER:?}" "${PROMETHEUS_URL:?}"
python3 -m pip install --quiet "inference-perf==${INFERENCE_PERF_VERSION:-0.2.0}"
case "$TEST" in
  p1) cfg=p1-throughput.yaml ;;
  p5) cfg=p5-routing-gain.yaml ;;
  *) echo "unknown test $TEST" >&2; exit 2 ;;
esac
mkdir -p "$OUT"
# shellcheck disable=SC2016  # the variable names are envsubst's argument, not shell expansions
envsubst '${BASE_URL} ${MODEL} ${TOKENIZER} ${PROMETHEUS_URL}' < "$HERE/$cfg" > "$OUT/config.yaml"
printf 'storage:\n  local_storage:\n    path: %s\n' "$OUT" >> "$OUT/config.yaml"
inference-perf --config_file "$OUT/config.yaml"
