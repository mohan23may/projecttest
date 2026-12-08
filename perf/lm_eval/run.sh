#!/usr/bin/env bash
# P3 / A1.13: run the quality-gate tasks (tasks.yaml) against one OpenAI-compatible endpoint with lm-evaluation-harness.
#
#   BASE_URL=https://<endpoint>/v1 MODEL=llama-3.1-8b-instruct TOKENIZER=meta-llama/Llama-3.1-8B-Instruct \
#     perf/lm_eval/run.sh results/baseline
# Run it for the baseline and the candidate endpoints, then: perf/lm_eval/compare.py results/baseline results/candidate
# API_KEY is read from the environment if the endpoint needs one. LIMIT=n runs n documents per task (smoke runs).
set -euo pipefail
OUT=${1:?output directory}
HERE=$(cd "$(dirname "$0")" && pwd)
: "${BASE_URL:?}" "${MODEL:?}" "${TOKENIZER:?}"
CONCURRENCY=${CONCURRENCY:-16}
VERSION=$(python3 -c "import yaml,sys; print(yaml.safe_load(open('$HERE/tasks.yaml'))['lm_eval_version'])")
python3 -m pip install --quiet "lm-eval[api]==$VERSION"
export OPENAI_API_KEY=${API_KEY:-unused}
limit=(); [ -n "${LIMIT:-}" ] && limit=(--limit "$LIMIT")

python3 - "$HERE/tasks.yaml" > "$OUT.tasks" <<'EOF'
import sys, yaml
for t in yaml.safe_load(open(sys.argv[1]))["tasks"]:
    print(t["name"], t["endpoint"], t["num_fewshot"])
EOF
while read -r task endpoint fewshot; do
  if [ "$endpoint" = completions ]; then
    model=local-completions
    args="model=$MODEL,base_url=$BASE_URL/completions,tokenizer=$TOKENIZER,num_concurrent=$CONCURRENCY,max_retries=3"
    chat=()
  else
    model=local-chat-completions
    args="model=$MODEL,base_url=$BASE_URL/chat/completions,num_concurrent=$CONCURRENCY,max_retries=3"
    chat=(--apply_chat_template)
  fi
  lm_eval --model "$model" --model_args "$args" --tasks "$task" --num_fewshot "$fewshot" "${chat[@]}" \
    --output_path "$OUT" --log_samples "${limit[@]}"
done < "$OUT.tasks"
rm -f "$OUT.tasks"
