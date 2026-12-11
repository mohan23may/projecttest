#!/usr/bin/env bash
# Static and server-side validation of deploy/, infra/ and the workflows (F.2, F.7, section 11.2 step 2).
#
#   scripts/validate-deploy.sh            # every check whose tool is installed; missing tools are reported as SKIP
#   STRICT=1 scripts/validate-deploy.sh   # a missing tool is a failure (CI)
#
# Tools looked up on PATH (or set the variable): helm, kubectl, kubeconform, kyverno, actionlint, tofu, go, python3
# (with PyYAML), docker. Optional inputs:
#   UPSTREAM_VALUES=dir   upstream chart defaults (<component>/values.yaml); FETCH_UPSTREAM=1 downloads them
#   SRC_CHARTS=dir        upstream chart sources (<component>/Chart.yaml) to render with our values
#   CRD_DIR=dir           CRDs of the pinned components; FETCH_CRDS=1 downloads them (deploy/tests/crd-sources.txt).
#                         They give kubeconform schemas for custom resources and are installed for the dry-run.
#   KUBE_APISERVER=path   a kube-apiserver binary: starts etcd (docker) + kube-apiserver and runs
#                         `kubectl apply --dry-run=server` on everything rendered, with the CRDs installed
#   TOFU_PLUGIN_MIRROR=dir   filesystem mirror of OpenTofu providers (for offline `tofu init`)
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${OUT:-$(mktemp -d)}
HELM=${HELM:-helm}; KUBECTL=${KUBECTL:-kubectl}; KUBECONFORM=${KUBECONFORM:-kubeconform}; KYVERNO=${KYVERNO:-kyverno}
ACTIONLINT=${ACTIONLINT:-actionlint}; TOFU=${TOFU:-tofu}; PYTHON=${PYTHON:-python3}
K8S_VERSION=${K8S_VERSION:-1.33.0}
PASS=(); FAIL=(); SKIP=()

step() { echo; echo "=== $*"; }
ok() { PASS+=("$1"); echo "PASS $1"; }
bad() { FAIL+=("$1"); echo "FAIL $1"; }
skip() { if [ "${STRICT:-0}" = 1 ]; then bad "$1 (tool missing: $2)"; else SKIP+=("$1 ($2)"); echo "SKIP $1: $2"; fi; }
have() { command -v "$1" >/dev/null 2>&1; }
run() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

mkdir -p "$OUT"/{rendered,apps,upstream}
echo "output in $OUT"

# ---- 1. Our charts --------------------------------------------------------------------------------------------
step "helm: platform-apps per environment, vllm-endpoint per model/GPU template"
if have "$HELM"; then
  for env in dev staging prod; do
    run "helm template platform-apps ($env)" bash -c \
      "'$HELM' template platform-$env '$ROOT/deploy/argocd/platform-apps' -f '$ROOT/deploy/environments/$env/blueprint.yaml' > '$OUT/rendered/platform-apps-$env.yaml'"
  done
  # Deployment profiles (deploy/environments/profiles): each renders; the air-gapped one names no public source.
  for profile in shared dedicated airgapped; do
    run "helm template platform-apps (staging, profile $profile)" bash -c \
      "'$HELM' template platform-staging '$ROOT/deploy/argocd/platform-apps' -f '$ROOT/deploy/environments/staging/blueprint.yaml' \
       -f '$ROOT/deploy/environments/profiles/$profile/profile.yaml' > '$OUT/profile-$profile.yaml'"
  done
  run "air-gapped profile references no public registry or chart repository" \
    "$PYTHON" "$ROOT/scripts/check-airgapped.py" --rendered "$OUT/profile-airgapped.yaml"
  run "helm lint vllm-endpoint" "$HELM" lint "$ROOT/deploy/charts/vllm-endpoint" --set tenant=org-test \
      --set model.servedName=m --set model.uri=s3://models/m
  for f in "$ROOT"/deploy/charts/vllm-endpoint/values/*.yaml; do
    name=$(basename "$f" .yaml)
    run "helm template vllm-endpoint ($name)" bash -c \
      "'$HELM' template ep-test '$ROOT/deploy/charts/vllm-endpoint' -n tenant-a --set tenant=org-test -f '$f' > '$OUT/rendered/vllm-$name.yaml'"
  done
  # Guard rails: the chart refuses an endpoint without a tenant and a canary on a multi-node endpoint.
  run "vllm-endpoint refuses missing tenant" bash -c \
    "! '$HELM' template x '$ROOT/deploy/charts/vllm-endpoint' -f '$ROOT/deploy/charts/vllm-endpoint/values/qwen2.5-7b-instruct-l40s.yaml' >/dev/null 2>&1"
  run "vllm-endpoint refuses multi-node canary" bash -c \
    "! '$HELM' template x '$ROOT/deploy/charts/vllm-endpoint' --set tenant=t --set rollout.enabled=true -f '$ROOT/deploy/charts/vllm-endpoint/values/llama-3.1-405b-instruct-h100-multinode.yaml' >/dev/null 2>&1"
  run "vllm-endpoint refuses a multi-node shape that does not add up" bash -c \
    "! '$HELM' template x '$ROOT/deploy/charts/vllm-endpoint' --set tenant=t --set multiNode.size=3 -f '$ROOT/deploy/charts/vllm-endpoint/values/llama-3.1-405b-instruct-h100-multinode.yaml' >/dev/null 2>&1"
  run "vllm-endpoint refuses request logging" bash -c \
    "! '$HELM' template x '$ROOT/deploy/charts/vllm-endpoint' --set tenant=t --set 'engine.extraArgs={--enable-log-requests}' -f '$ROOT/deploy/charts/vllm-endpoint/values/qwen2.5-7b-instruct-l40s.yaml' >/dev/null 2>&1"
  # The console's Python renderer of the chart against `helm template` (docs/SERVING.md).
  run "serving parity (console renderer vs helm template)" env HELM="$HELM" "$ROOT/scripts/check-serving-parity.sh"
else
  skip "helm checks" "helm not found"
fi

# ---- 2. ApplicationSets -> Applications ------------------------------------------------------------------------
step "appset-render: expand the ApplicationSets into Applications"
if have go && [ -s "$OUT/rendered/platform-apps-dev.yaml" ]; then
  (cd "$ROOT/deploy/tools/appset-render" && go build -o "$OUT/appset-render" .) || bad "build appset-render"
  for env in dev staging prod; do
    run "appset-render ($env)" bash -c \
      "'$OUT/appset-render' -clusters '$ROOT/deploy/tests/clusters.yaml' < '$OUT/rendered/platform-apps-$env.yaml' > '$OUT/apps/applications-$env.yaml'"
  done
  # Every enabled component appears once per cluster of the environment; prod Applications never auto-sync.
  run "prod Applications have no automated sync" bash -c "! grep -q 'automated:' '$OUT/apps/applications-prod.yaml'"
  run "stateful components never prune" "$PYTHON" - "$OUT/apps" <<'EOF'
import glob, sys, yaml
bad = []
for f in glob.glob(sys.argv[1] + "/applications-*.yaml"):
    for app in yaml.safe_load_all(open(f)):
        if not app:
            continue
        comp = app["metadata"]["labels"]["platform.example/component"]
        opts = app["spec"]["syncPolicy"].get("syncOptions", [])
        if comp in ("harbor", "keycloak", "mlflow") and "Prune=false" not in opts:
            bad.append(app["metadata"]["name"])
print("missing Prune=false:", bad) if bad else None
sys.exit(1 if bad else 0)
EOF
else
  skip "appset-render" "go not found or platform-apps not rendered"
fi

# ---- 3. Plain manifests --------------------------------------------------------------------------------------
step "kustomize: plain-manifest components"
if have "$KUBECTL"; then
  for d in "$ROOT"/deploy/components/*/manifests; do
    comp=$(basename "$(dirname "$d")")
    if [ -f "$d/kustomization.yaml" ]; then
      run "kustomize build $comp" bash -c "'$KUBECTL' kustomize '$d' > '$OUT/rendered/manifests-$comp.yaml'"
    else
      cat "$d"/*.yaml > "$OUT/rendered/manifests-$comp.yaml"
    fi
  done
  cp "$ROOT/deploy/argocd/root/root-apps.yaml" "$OUT/rendered/root-apps.yaml"
  # P11 chaos experiments are applied by hand in staging; they get the same schema and dry-run checks.
  cp "$ROOT/perf/chaos/p11-resilience.yaml" "$OUT/rendered/perf-chaos-p11.yaml"
else
  skip "kustomize" "kubectl not found"
fi

step "dashboard JSON (F.6)"
run "tenant dashboard is valid and tenant-scoped" "$PYTHON" - "$ROOT/deploy/components/platform-dashboards/manifests/tenant-overview.json" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))
names = [v["name"] for v in d["templating"]["list"]]
assert names == ["datasource", "tenant", "namespace"], names
exprs = [t["expr"] for p in d["panels"] for t in p.get("targets", [])]
assert exprs and all('namespace=~"$namespace"' in e for e in exprs), "every query must be scoped to the tenant's namespaces"
assert any("DCGM_" in e for e in exprs) and any("vllm:" in e for e in exprs)
print(len(d["panels"]), "panels,", len(exprs), "queries")
EOF
run "fleet operator dashboard is valid and reads DCGM busy" "$PYTHON" - "$ROOT/deploy/components/platform-dashboards/manifests/fleet-operator.json" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))
assert [v["name"] for v in d["templating"]["list"]] == ["datasource", "model", "host"]
assert "operator" in d["tags"] and "tenant" not in d["tags"]
exprs = [t["expr"] for p in d["panels"] for t in p.get("targets", [])]
assert exprs and all('Hostname=~"$host"' in e for e in exprs)
assert any("DCGM_FI_PROF_SM_UTIL_RATIO" in e for e in exprs) and any("changes(DCGM_FI_DEV_XID_ERROR{" in e for e in exprs)
print(len(d["panels"]), "panels,", len(exprs), "queries")
EOF

# ---- 4. Schemas ------------------------------------------------------------------------------------------------
step "CRDs of the pinned components"
CRD_DIR=${CRD_DIR:-}
if [ -z "$CRD_DIR" ] && [ "${FETCH_CRDS:-0}" = 1 ]; then
  CRD_DIR=$OUT/crds; mkdir -p "$CRD_DIR"
  grep -v '^#' "$ROOT/deploy/tests/crd-sources.txt" | while read -r name path; do
    [ -z "$name" ] && continue
    curl -fsSL -m 60 -o "$CRD_DIR/$name.yaml" "https://raw.githubusercontent.com/$path" || echo "could not fetch $name"
  done
fi
if [ -n "$CRD_DIR" ]; then
  run "CRDs to JSON schemas" "$PYTHON" "$ROOT/scripts/crd-to-jsonschema.py" "$OUT/schemas" "$CRD_DIR"/*.yaml
else
  skip "CRD schemas" "set CRD_DIR or FETCH_CRDS=1 (custom resources without a catalogue schema will fail kubeconform)"
fi

step "kubeconform: Kubernetes and CRD schemas"
if have "$KUBECONFORM"; then
  run "kubeconform" "$KUBECONFORM" -strict -summary -kubernetes-version "$K8S_VERSION" \
    -schema-location default -schema-location "$OUT/schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
    -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
    "$OUT/rendered" "$OUT/apps"
else
  skip "kubeconform" "kubeconform not found"
fi

# ---- 5. Policy tests -------------------------------------------------------------------------------------------
step "kyverno: F.7 policy tests"
if have "$KYVERNO"; then
  run "kyverno test" "$KYVERNO" test "$ROOT/deploy/tests/kyverno"
  # Our own vLLM templates must pass the policies they will meet in a tenant namespace.
  run "kyverno apply to vllm-endpoint renders" bash -c "cat '$OUT'/rendered/vllm-*.yaml > '$OUT/vllm-all.yaml' && \
    '$KYVERNO' apply '$ROOT/deploy/components/kyverno-policies/manifests/policies.yaml' --resource '$OUT/vllm-all.yaml' \
    --values-file '$ROOT/deploy/tests/kyverno/values.yaml' --remove-color | tee '$OUT/kyverno-apply.txt' | tail -3; \
    grep -q 'fail: 0, warn: 0, error: 0' '$OUT/kyverno-apply.txt'"
else
  skip "kyverno" "kyverno CLI not found"
fi

# ---- 6. Upstream chart defaults ----------------------------------------------------------------------------------
step "component values against upstream chart defaults"
UPSTREAM_VALUES=${UPSTREAM_VALUES:-}
if [ -z "$UPSTREAM_VALUES" ] && [ "${FETCH_UPSTREAM:-0}" = 1 ]; then
  UPSTREAM_VALUES=$OUT/upstream
  grep -v '^#' "$ROOT/deploy/tests/upstream-chart-sources.txt" | while read -r comp path; do
    [ -z "$comp" ] && continue
    mkdir -p "$UPSTREAM_VALUES/$comp"
    curl -fsSL -m 60 -o "$UPSTREAM_VALUES/$comp/values.yaml" "https://raw.githubusercontent.com/$path/values.yaml" \
      || echo "could not fetch $comp"
  done
fi
if [ -n "$UPSTREAM_VALUES" ]; then
  run "check-chart-values" "$PYTHON" "$ROOT/scripts/check-chart-values.py" "$UPSTREAM_VALUES"
else
  skip "check-chart-values" "set UPSTREAM_VALUES or FETCH_UPSTREAM=1"
fi

step "render upstream charts with our values"
render_upstream() { # component chart-ref [version]
  local comp=$1 ref=$2 ver=${3:-} ns
  ns=$(awk -v c="  $comp:" '$0==c{f=1;next} f&&/namespace:/{print $2;exit}' "$ROOT/deploy/argocd/platform-apps/values.yaml")
  local args=(template "$comp" "$ref" -n "$ns" --include-crds --kube-version "$K8S_VERSION")
  [ -f "$ROOT/deploy/components/$comp/values.yaml" ] && args+=(-f "$ROOT/deploy/components/$comp/values.yaml")
  [ -n "$ver" ] && args+=(--version "$ver")
  [ -f "$ROOT/deploy/environments/staging/values/$comp.yaml" ] && args+=(-f "$ROOT/deploy/environments/staging/values/$comp.yaml")
  run "helm template upstream $comp" bash -c "'$HELM' ${args[*]@Q} > '$OUT/upstream-rendered-$comp.yaml'"
}
if have "$HELM"; then
  # OCI charts on Docker Hub (reachable from most CI runners).
  render_upstream envoy-gateway oci://docker.io/envoyproxy/gateway-helm v1.10.0
  render_upstream ai-gateway-crds oci://docker.io/envoyproxy/ai-gateway-crds-helm v1.3.0
  render_upstream ai-gateway oci://docker.io/envoyproxy/ai-gateway-helm v1.3.0
  if [ -n "${SRC_CHARTS:-}" ]; then
    for c in "$SRC_CHARTS"/*/; do render_upstream "$(basename "$c")" "$c"; done
  fi
else
  skip "upstream chart renders" "helm not found"
fi

# ---- 7. Server-side dry-run --------------------------------------------------------------------------------------
step "kubectl apply --dry-run=server against a real kube-apiserver"
if [ -n "${KUBE_APISERVER:-}" ] && have docker && have "$KUBECTL"; then
  CRD_DIR="$CRD_DIR" "$ROOT/scripts/kube-dryrun.sh" "$OUT" && ok "server-side dry-run" || bad "server-side dry-run"
else
  skip "server-side dry-run" "set KUBE_APISERVER and have docker"
fi

# ---- 8. Workflows and infrastructure -----------------------------------------------------------------------------
step "actionlint"
if have "$ACTIONLINT"; then run "actionlint" bash -c "cd '$ROOT' && '$ACTIONLINT' .github/workflows/*.yml"; else skip "actionlint" "actionlint not found"; fi

step "perf harness (P1-P14): unit tests, config syntax, k6 script parse"
if "$PYTHON" -c "import pytest, yaml" 2>/dev/null; then
  run "perf unit tests" "$PYTHON" -m pytest -q "$ROOT/perf/tests"
  run "perf YAML configs parse" "$PYTHON" -c "import glob, sys, yaml
files = [f for f in glob.glob(sys.argv[1] + '/perf/**/*.yaml', recursive=True)]
[list(yaml.safe_load_all(open(f))) for f in files]; print(len(files), 'files')" "$ROOT"
else
  skip "perf unit tests" "python with pytest and PyYAML not found"
fi
if have docker && docker image inspect grafana/k6:1.0.0 >/dev/null 2>&1; then
  for f in "$ROOT"/perf/k6/p*.js; do
    run "k6 inspect $(basename "$f")" bash -c "docker run --rm -v '$ROOT/perf/k6':/k6 grafana/k6:1.0.0 inspect \
      -e BASE_URL=http://127.0.0.1:1/v1 /k6/$(basename "$f") >/dev/null"
  done
else
  skip "k6 inspect" "docker image grafana/k6:1.0.0 not present"
fi

step "OpenTofu: fmt, init -backend=false, validate per environment"
if have "$TOFU"; then
  run "tofu fmt -check" "$TOFU" fmt -check -recursive "$ROOT/infra"
  CLI_CFG=""
  if [ -n "${TOFU_PLUGIN_MIRROR:-}" ]; then
    CLI_CFG=$OUT/tofurc
    printf 'provider_installation {\n  filesystem_mirror {\n    path = "%s"\n  }\n}\n' "$TOFU_PLUGIN_MIRROR" > "$CLI_CFG"
  fi
  # Work on a copy so `tofu init` leaves no .terraform directory or lock file in the repository.
  rm -rf "$OUT/infra" && cp -r "$ROOT/infra" "$OUT/infra"
  for env in dev staging prod; do
    run "tofu validate ($env)" bash -c "cd '$OUT/infra/environments/$env' && \
      TF_CLI_CONFIG_FILE='$CLI_CFG' '$TOFU' init -backend=false -input=false >'$OUT/tofu-init-$env.log' 2>&1 \
      || { tail -20 '$OUT/tofu-init-$env.log'; exit 1; }; '$TOFU' validate"
  done
else
  skip "tofu" "tofu not found"
fi

echo
echo "=== summary: ${#PASS[@]} passed, ${#FAIL[@]} failed, ${#SKIP[@]} skipped"
for s in "${SKIP[@]}"; do echo "  skipped: $s"; done
for f in "${FAIL[@]}"; do echo "  failed: $f"; done
[ ${#FAIL[@]} -eq 0 ]
