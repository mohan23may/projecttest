#!/usr/bin/env bash
# Acceptance run for programme work package C.10 ("done when a customer automates a full deployment from code"):
# builds the provider, starts the real API locally with mock adapters (AUTH_MODE=mock, seeded sample data, a scratch
# SQLite database), runs `tofu apply` on examples/full-deployment, calls the deployed endpoint with the new API key,
# then runs `tofu destroy` and checks nothing is left running. The server is stopped on exit. Development only.
#
#   terraform-provider/scripts/acceptance.sh
#
# Environment: PYTHON (a Python with the API's requirements; default python3), TOFU (default: tofu on PATH),
# GO (default: go on PATH), WORK (scratch directory; default a new temporary directory).
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
repo="$(cd "$here/.." && pwd)"
PYTHON="${PYTHON:-python3}"
TOFU="${TOFU:-tofu}"
GO="${GO:-go}"
WORK="${WORK:-$(mktemp -d)}"
mkdir -p "$WORK/bin" "$WORK/example"

echo "== build provider into $WORK/bin"
(cd "$here" && "$GO" build -o "$WORK/bin/terraform-provider-aicloud" .)

cat > "$WORK/tofurc" <<EOF
provider_installation {
  dev_overrides {
    "registry.opentofu.org/example/aicloud" = "$WORK/bin"
  }
  direct {}
}
EOF

port="$("$PYTHON" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
api="http://127.0.0.1:$port"
echo "== start API on $api (database $WORK/api.db)"
(cd "$repo/api" && AUTH_MODE=mock SEED_ON_START=1 RECONCILE_INTERVAL=0 DATABASE_URL="sqlite:///$WORK/api.db" \
  exec "$PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$port" --log-level warning) > "$WORK/api.log" 2>&1 &
server=$!
trap 'kill $server 2>/dev/null || true; wait $server 2>/dev/null || true' EXIT
for _ in $(seq 1 100); do
  "$PYTHON" -c "import urllib.request; urllib.request.urlopen('$api/healthz')" 2>/dev/null && break
  sleep 0.2
done

call() {  # call METHOD PATH [JSON] [HEADER=VALUE]: prints the response body, fails on HTTP errors
  "$PYTHON" - "$api" "$@" <<'PY'
import json, sys, urllib.request
api, method, path = sys.argv[1:4]
body = sys.argv[4].encode() if len(sys.argv) > 4 and sys.argv[4] else None
headers = {"Content-Type": "application/json"}
for h in sys.argv[5:]:
    k, v = h.split("=", 1)
    headers[k] = v
req = urllib.request.Request(api + path, data=body, method=method, headers=headers)
print(urllib.request.urlopen(req).read().decode())
PY
}
admin="Authorization=Bearer dev:admin@harbourbank.test"

echo "== operator: entitle the sample organisation to inference, models and bare metal"
org="$(call GET /v1/organisation "" "$admin" | "$PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
call PUT "/v1/internal/organisations/$org/entitlements" \
  '{"services": ["k8s", "slurm", "gpu_instances", "jobs", "models", "inference", "serverless", "bare_metal"]}' \
  "X-Operator-Key=dev-operator-key" > /dev/null

cp "$here/examples/full-deployment/main.tf" "$WORK/example/"
export TF_CLI_CONFIG_FILE="$WORK/tofurc" AICLOUD_API_URL="$api" AICLOUD_TOKEN="dev:admin@harbourbank.test"
cd "$WORK/example"

echo "== tofu apply"
"$TOFU" apply -auto-approve -input=false -no-color
"$TOFU" output -no-color

echo "== the deployed endpoint answers with the new API key"
model="$("$TOFU" output -raw endpoint_model)"
key="$("$TOFU" output -raw api_key)"
call POST /v1/inference/chat/completions "{\"model\": \"$model\", \"messages\": [{\"role\": \"user\", \"content\": \"Hello\"}]}" \
  "Authorization=Bearer $key" | "$PYTHON" -c 'import json,sys; r=json.load(sys.stdin); assert r["object"]=="chat.completion", r; print("chat ok:", r["model"], r["usage"])'

echo "== second plan is empty (no drift)"
"$TOFU" plan -detailed-exitcode -input=false -no-color > "$WORK/plan2.txt" || { cat "$WORK/plan2.txt"; exit 1; }

project="$("$TOFU" output -raw project_id)"
echo "== tofu destroy"
"$TOFU" destroy -auto-approve -input=false -no-color

echo "== nothing left running"
call GET "/v1/endpoints?project_id=$project" "" "$admin" | "$PYTHON" -c 'import json,sys; b=json.load(sys.stdin); assert b["items"]==[], b; print("endpoints: none")'
call GET "/v1/bare-metal?project_id=$project" "" "$admin" | "$PYTHON" -c 'import json,sys; b=json.load(sys.stdin); assert all(a["status"]=="released" for a in b["items"]), b; print("bare metal: released")'
call GET "/v1/api-keys?project_id=$project" "" "$admin" | "$PYTHON" -c 'import json,sys; b=json.load(sys.stdin); assert all(k["revoked_at"] for k in b["items"]), b; print("api keys: revoked")'
echo "== acceptance passed"
