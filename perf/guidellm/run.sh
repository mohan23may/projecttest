#!/usr/bin/env bash
# GuideLLM runs for P1 (throughput and latency at rising load), P4 (cache effectiveness with replayed multi-turn
# traces) and P14 (the same profile against an external provider such as Fireworks, for the speed and price gap).
# Data is synthetic (token counts, or generated filler text from gen_multiturn.py); no customer prompt or model output
# is stored, results are aggregate metrics in JSON. summarise.py checks them against targets.yaml (the target sheet).
#
#   TARGET=https://<endpoint>/v1 MODEL=llama-3.1-8b-instruct PROCESSOR=meta-llama/Llama-3.1-8B-Instruct \
#     perf/guidellm/run.sh p1|p4|p14 results/
# API_KEY is read from the environment when the target needs one.
set -euo pipefail
TEST=${1:?p1|p4|p14}
OUT=${2:-results}
: "${TARGET:?}" "${MODEL:?}" "${PROCESSOR:?}"
GUIDELLM_VERSION=${GUIDELLM_VERSION:-0.3.0}
python3 -m pip install --quiet "guidellm==$GUIDELLM_VERSION"
mkdir -p "$OUT"
[ -n "${API_KEY:-}" ] && export GUIDELLM__OPENAI__API_KEY="$API_KEY"

# Token shapes from section 14.5: chat (short in, medium out), RAG (long in, short out), generation (short in, long out).
PROFILES=(
  "chat:prompt_tokens=512,prompt_tokens_stdev=128,output_tokens=256,output_tokens_stdev=64"
  "rag:prompt_tokens=4096,prompt_tokens_stdev=512,output_tokens=256"
  "generation:prompt_tokens=256,output_tokens=1024,output_tokens_stdev=256"
)

run() { # name data rate-type extra...
  local name=$1 data=$2 rate_type=$3; shift 3
  guidellm benchmark --target "$TARGET" --model "$MODEL" --processor "$PROCESSOR" \
    --data "$data" --rate-type "$rate_type" "$@" --output-path "$OUT/$TEST-$name.json"
}

case "$TEST" in
  p1)  # Max sustainable throughput: sweep from synchronous to saturation; tokens/s per GPU feeds P2.
    for p in "${PROFILES[@]}"; do run "${p%%:*}" "${p#*:}" sweep --max-seconds "${MAX_SECONDS:-120}"; done ;;
  p4)  # Same traffic twice: multi-turn traces (each turn resends the conversation so far) and the same token counts
       # with no shared prefix. The TTFT difference is the cache gain; METRICS_URL (the endpoint's /metrics) gives the
       # vLLM prefix-cache hit rate over each run.
    python3 "$(dirname "$0")/gen_multiturn.py" --conversations "${CONVERSATIONS:-200}" --out "$OUT/p4-multiturn.jsonl"
    python3 "$(dirname "$0")/gen_multiturn.py" --conversations "${CONVERSATIONS:-200}" --no-shared-prefix \
      --out "$OUT/p4-unique.jsonl"
    for d in multiturn unique; do
      before=$(python3 "$(dirname "$0")/summarise.py" --cache-counters "${METRICS_URL:-}")
      run "$d" "$OUT/p4-$d.jsonl" concurrent --rate "${CONCURRENCY:-16}" --max-seconds "${MAX_SECONDS:-300}"
      after=$(python3 "$(dirname "$0")/summarise.py" --cache-counters "${METRICS_URL:-}")
      python3 "$(dirname "$0")/summarise.py" --cache-hit-rate "$before" "$after" > "$OUT/p4-$d.cache.json"
    done ;;
  p14) # External comparison: the same chat profile at fixed rates against an external OpenAI-compatible API.
    run chat-external "${PROFILES[0]#*:}" constant --rate "${RATE:-2}" --max-seconds "${MAX_SECONDS:-300}" ;;
  *) echo "unknown test $TEST" >&2; exit 2 ;;
esac
python3 "$(dirname "$0")/summarise.py" --targets "$(dirname "$0")/targets.yaml" --test "$TEST" "$OUT"/"$TEST"-*.json
