#!/usr/bin/env bash
# F.8 / E2 thin slice: one tenant end to end through the console API, as section 11's first release gate.
#   tenant (organisation + entitlements) -> project with a cluster -> endpoint with the catalogue model deployed
#   -> one chat request through the gateway -> usage collected -> one ledger record for that tenant and project.
#
#   API_URL=http://localhost:8000 OPERATOR_KEY=... scripts/thin-slice.sh
# Sign-in: THIN_SLICE_TOKEN (an OIDC access token for the tenant admin) in staging; without it the script uses the
# development sign-in `Bearer dev:<admin email>`, which the API accepts only when AUTH_MODE=mock.
# Names carry a run id, so the script can run repeatedly against one environment. The chat message is a fixed test
# string; the script prints ids and counts only, never the model's answer.
set -euo pipefail
API_URL=${API_URL:-http://localhost:8000}
: "${OPERATOR_KEY:?set OPERATOR_KEY}"
RUN=${THIN_SLICE_RUN:-$(date +%s)}
ORG="thin-slice-$RUN"
ADMIN="admin@$ORG.platform.example"
PROJECT="ts-$RUN"
GPU_TYPE=${THIN_SLICE_GPU_TYPE:-H100}
MODEL=${THIN_SLICE_MODEL:-llama-3.1-8b-instruct}
AUTH="Bearer ${THIN_SLICE_TOKEN:-dev:$ADMIN}"
PY=${PYTHON:-python3}

step() { printf '\n== %s\n' "$*"; }
# call METHOD PATH [JSON] [extra curl args...]: prints the body, fails on a non-2xx status.
call() {
  local method=$1 path=$2 body=${3:-} out status
  shift 3 || shift $#
  out=$(mktemp)
  local args=(-sS -o "$out" -w '%{http_code}' -X "$method" "$API_URL$path" -H 'Content-Type: application/json' "$@")
  [ -n "$body" ] && args+=(--data "$body")
  status=$(curl "${args[@]}")
  if [ "${status:0:1}" != 2 ]; then
    echo "FAIL $method $path -> $status: $(head -c 500 "$out")" >&2
    rm -f "$out"
    exit 1
  fi
  cat "$out"
  rm -f "$out"
}
user() { call "$1" "$2" "${3:-}" -H "Authorization: $AUTH"; }
op() { call "$1" "$2" "${3:-}" -H "X-Operator-Key: $OPERATOR_KEY"; }
json() { "$PY" -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1], {}, {'d': d}))" "$1"; }

step "1. tenant: organisation $ORG and its services"
ORG_ID=$(op POST /v1/internal/organisations \
  "{\"name\": \"$ORG\", \"gpu_quota_total\": 8, \"billing_mode\": \"usage\", \"admin_email\": \"$ADMIN\"}" | json "d['id']")
op PUT "/v1/internal/organisations/$ORG_ID/entitlements" \
  '{"services": ["inference", "serverless", "models", "observability", "security"]}' >/dev/null
echo "organisation $ORG_ID"

step "2. cluster: project $PROJECT with a new $GPU_TYPE cluster"
PROJECT_JSON=$(user POST /v1/projects "{\"name\": \"$PROJECT\", \"gpu_quota\": 2, \"services\": [\"inference\", \"models\"],
  \"new_cluster\": {\"name\": \"$PROJECT-gpu\", \"type\": \"kubernetes\", \"gpu_type\": \"$GPU_TYPE\", \"gpu_count\": 2}}")
PROJECT_ID=$(json "d['id']" <<<"$PROJECT_JSON")
CLUSTERS=$(user GET /v1/clusters | json "len(d) if isinstance(d, list) else len(d.get('items', []))")
echo "project $PROJECT_ID, clusters visible to the tenant: $CLUSTERS"
[ "$CLUSTERS" -ge 1 ]

step "3. endpoint: dedicated endpoint with catalogue model $MODEL"
VERSION_ID=$(user GET "/v1/models?project_id=$PROJECT_ID&source=catalogue&limit=100" | \
  json "next(m['latest_version']['id'] for m in d['items'] if m['name'] == '$MODEL' and m['latest_version'])")
ENDPOINT_ID=$(user POST "/v1/endpoints?project_id=$PROJECT_ID" \
  "{\"name\": \"chat\", \"type\": \"dedicated\", \"gpu_type\": \"$GPU_TYPE\", \"min_replicas\": 1, \"max_replicas\": 1}" | json "d['id']")
user POST "/v1/endpoints/$ENDPOINT_ID/deploy?project_id=$PROJECT_ID" "{\"model_version_id\": \"$VERSION_ID\"}" >/dev/null
echo "endpoint $ENDPOINT_ID serving model version $VERSION_ID"

step "4. one request through the gateway"
USAGE=$(user POST "/v1/playground/chat?project_id=$PROJECT_ID" \
  "{\"endpoint_id\": \"$ENDPOINT_ID\", \"max_tokens\": 16, \"temperature\": 0,
    \"messages\": [{\"role\": \"user\", \"content\": \"Thin slice check: reply with OK.\"}]}" | json "d.get('usage')")
echo "response usage: $USAGE"

step "5. usage collected into the ledger"
op POST /v1/internal/usage/collect "{\"organisation_ids\": [\"$ORG_ID\"]}" >/dev/null
REPORT=$(user GET "/v1/usage?project_id=$PROJECT_ID&group_by=meter")
RECORDS=$(json "sum(1 for l in d['lines'] if l['project_id'] == '$PROJECT_ID')" <<<"$REPORT")
TENANT=$(json "d['organisation_id']" <<<"$REPORT")
echo "ledger records for the project: $RECORDS (organisation $TENANT); meters: $(json "d['totals']['by_meter']" <<<"$REPORT")"
if [ "$TENANT" != "$ORG_ID" ] || [ "$RECORDS" -lt 1 ]; then
  echo "FAIL: expected at least one ledger record for organisation $ORG_ID, project $PROJECT_ID" >&2
  exit 1
fi
printf '\nthin slice PASS: organisation %s, project %s, endpoint %s, %s ledger record(s)\n' \
  "$ORG_ID" "$PROJECT_ID" "$ENDPOINT_ID" "$RECORDS"
