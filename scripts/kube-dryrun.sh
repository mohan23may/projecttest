#!/usr/bin/env bash
# Server-side dry-run of everything scripts/validate-deploy.sh rendered, against a real kube-apiserver backed by etcd
# in Docker (no kubelet or controllers are needed for admission and schema validation).
#
#   KUBE_APISERVER=/path/to/kube-apiserver CRD_DIR=dir scripts/kube-dryrun.sh OUT_DIR
#
# CRDs are installed for real from CRD_DIR (*.yaml) and from any CustomResourceDefinition in the rendered upstream
# charts; namespaces are created for real; every other object is applied with --dry-run=server, so the API server
# checks it against the built-in and CRD OpenAPI schemas.
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$1
KUBECTL=${KUBECTL:-kubectl}
WORK=$(mktemp -d)
ETCD_IMAGE=${ETCD_IMAGE:-gcr.io/etcd-development/etcd:v3.5.21}
PORT=${APISERVER_PORT:-16443}; ETCD_PORT=${ETCD_PORT:-23790}
NAME=etcd-dryrun-$$

cleanup() {
  [ -n "${APISERVER_PID:-}" ] && kill "$APISERVER_PID" 2>/dev/null
  docker rm -f "$NAME" >/dev/null 2>&1
  rm -rf "$WORK"
}
trap cleanup EXIT

docker run -d --rm --name "$NAME" --network host "$ETCD_IMAGE" /usr/local/bin/etcd --data-dir /tmp/etcd \
  --listen-client-urls "http://127.0.0.1:$ETCD_PORT" --advertise-client-urls "http://127.0.0.1:$ETCD_PORT" \
  --listen-peer-urls "http://127.0.0.1:$((ETCD_PORT + 10))" >/dev/null || exit 1

openssl genrsa -out "$WORK/sa.key" 2048 2>/dev/null
openssl rsa -in "$WORK/sa.key" -pubout -out "$WORK/sa.pub" 2>/dev/null
TOKEN=$(openssl rand -hex 16)
echo "$TOKEN,admin,admin,system:masters" > "$WORK/tokens.csv"

"$KUBE_APISERVER" --etcd-servers="http://127.0.0.1:$ETCD_PORT" --secure-port="$PORT" --bind-address=127.0.0.1 \
  --cert-dir="$WORK/certs" --token-auth-file="$WORK/tokens.csv" --authorization-mode=RBAC \
  --service-account-issuer=https://kubernetes.default.svc --service-account-key-file="$WORK/sa.pub" \
  --service-account-signing-key-file="$WORK/sa.key" --service-cluster-ip-range=10.96.0.0/16 \
  --enable-admission-plugins=NamespaceLifecycle,ServiceAccount >"$WORK/apiserver.log" 2>&1 &
APISERVER_PID=$!

cat > "$WORK/kubeconfig" <<EOF
apiVersion: v1
kind: Config
clusters: [{name: dryrun, cluster: {server: "https://127.0.0.1:$PORT", insecure-skip-tls-verify: true}}]
users: [{name: admin, user: {token: "$TOKEN"}}]
contexts: [{name: dryrun, context: {cluster: dryrun, user: admin}}]
current-context: dryrun
EOF
export KUBECONFIG=$WORK/kubeconfig
for _ in $(seq 1 60); do "$KUBECTL" get --raw /readyz >/dev/null 2>&1 && break; sleep 1; done
"$KUBECTL" get --raw /readyz >/dev/null || { tail -20 "$WORK/apiserver.log"; exit 1; }
echo "kube-apiserver $("$KUBECTL" version -o json | "${PYTHON:-python3}" -c 'import json,sys; print(json.load(sys.stdin)["serverVersion"]["gitVersion"])') ready"

# Split every rendered file into CRDs, namespaces and the rest, remembering the namespace each file deploys to.
"${PYTHON:-python3}" - "$OUT" "$WORK" "$ROOT/deploy/argocd/platform-apps/values.yaml" "${CRD_DIR:-}" <<'EOF'
import glob, os, sys, yaml
out, work, catalogue, crd_dir = sys.argv[1:5]
components = yaml.safe_load(open(catalogue))["components"]
crds, namespaces, plan = [], {"argocd", "tenant-a"}, []

def target_ns(path):
    base = os.path.basename(path)[:-5]
    for prefix in ("upstream-rendered-", "manifests-"):
        if base.startswith(prefix):
            return components.get(base[len(prefix):], {}).get("namespace", "default")
    if base.startswith("vllm-"):
        return "tenant-a"
    return "argocd"

files = sorted(glob.glob(f"{out}/rendered/*.yaml") + glob.glob(f"{out}/apps/*.yaml") + glob.glob(f"{out}/upstream-rendered-*.yaml"))
crd_files = sorted(glob.glob(f"{crd_dir}/*.yaml")) if crd_dir else []
for f in crd_files + files:
    ns = target_ns(f)
    rest = []
    for doc in yaml.safe_load_all(open(f)):
        if not isinstance(doc, dict) or "kind" not in doc:
            continue
        if doc["kind"] == "CustomResourceDefinition":
            # Some upstream CRD sources carry Helm template text in their labels; drop such labels.
            labels = doc["metadata"].get("labels") or {}
            doc["metadata"]["labels"] = {k: v for k, v in labels.items() if "{{" not in str(v)}
            crds.append(doc)
        elif f in crd_files:
            continue
        elif doc["kind"] == "Namespace":
            namespaces.add(doc["metadata"]["name"])
        else:
            rest.append(doc)
    # One apply per namespace: objects that name their own namespace (e.g. a chart putting a Role in kube-system)
    # go with that namespace, the rest with the file's target namespace.
    by_ns = {}
    for doc in rest:
        by_ns.setdefault(doc.get("metadata", {}).get("namespace") or ns, []).append(doc)
    for obj_ns, docs in sorted(by_ns.items()):
        namespaces.add(obj_ns)
        target = f"{work}/apply-{len(plan):03d}.yaml"
        yaml.safe_dump_all(docs, open(target, "w"))
        plan.append(f"{target} {obj_ns} {os.path.basename(f)} {len(docs)}")
# The same CRD can come from several charts: keep the last copy of each.
unique = {c["metadata"]["name"]: c for c in crds}
yaml.safe_dump_all(list(unique.values()), open(f"{work}/crds.yaml", "w"))
open(f"{work}/namespaces.txt", "w").write("\n".join(sorted(namespaces)) + "\n")
open(f"{work}/plan.txt", "w").write("\n".join(plan) + "\n")
print(f"{len(unique)} CRDs, {len(namespaces)} namespaces, {len(plan)} files to dry-run")
EOF

"$KUBECTL" apply --server-side --force-conflicts -f "$WORK/crds.yaml" >/dev/null || exit 1
"$KUBECTL" wait --for=condition=Established crd --all --timeout=120s >/dev/null || exit 1
# No controller-manager runs here, so create each namespace's default service account as it would.
while read -r ns; do
  "$KUBECTL" create namespace "$ns" >/dev/null 2>&1
  "$KUBECTL" -n "$ns" create serviceaccount default >/dev/null 2>&1
done < "$WORK/namespaces.txt"
sleep 2   # let discovery pick up the new CRDs

failed=0
while read -r file ns label count; do
  [ -z "$file" ] && continue
  if msg=$("$KUBECTL" apply --dry-run=server --server-side --force-conflicts -n "$ns" -f "$file" 2>&1); then
    echo "PASS dry-run $label ($count objects, namespace $ns)"
  else
    echo "FAIL dry-run $label (namespace $ns)"; echo "$msg" | grep -v ' (server dry run)$' | head -20; failed=1
  fi
done < "$WORK/plan.txt"
exit $failed
