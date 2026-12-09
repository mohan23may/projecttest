#!/usr/bin/env bash
# Serving parity (docs/SERVING.md): the console's Python renderer of the vllm-endpoint chart
# (api/app/products/deploy/chart.py) against `helm template` of the chart itself.
#
#   scripts/check-serving-parity.sh            # compare; exit 1 on any difference
#   scripts/check-serving-parity.sh --update   # rewrite the golden files in api/tests/fixtures/serving
#
# 1. The wizard's chart values for each scenario in api/tests/serving_scenarios.py must equal the committed
#    <name>.values.yaml, and `helm template` of the chart with them must equal the committed <name>.helm.yaml
#    (parsed and compared as a set of objects, so Helm's formatting and document order do not matter).
# 2. The Python renderer must reproduce `helm template` for the scenarios and for every per-model template in
#    deploy/charts/vllm-endpoint/values/.
# api/tests/test_serving_chart.py runs the Python side of 1 and 2 against the committed golden files without Helm.
# Needs helm (v3) and the API's Python (api/.venv, or set PYTHON).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
HELM=${HELM:-helm}
PYTHON=${PYTHON:-$ROOT/api/.venv/bin/python}
[ -x "$PYTHON" ] || PYTHON=python3
UPDATE=0; [ "${1:-}" = "--update" ] && UPDATE=1
CHART=$ROOT/deploy/charts/vllm-endpoint
FIX=$ROOT/api/tests/fixtures/serving
NS=tenant-parity

if ! command -v "$HELM" >/dev/null 2>&1; then
  echo "check-serving-parity: helm not found (set HELM=/path/to/helm). pytest still compares the renderer with the committed golden files." >&2
  exit 2
fi
echo "check-serving-parity: $("$HELM" version --short 2>/dev/null || "$HELM" version)"

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
(cd "$ROOT/api" && "$PYTHON" -m tests.serving_scenarios "$TMP")
mkdir -p "$FIX"

for values in "$TMP"/*.values.yaml; do
  name=$(basename "$values" .values.yaml)
  "$HELM" template "$(cat "$TMP/$name.release")" "$CHART" -n "$NS" -f "$values" > "$TMP/$name.helm.yaml"
  if [ "$UPDATE" = 1 ]; then
    cp "$values" "$FIX/$name.values.yaml"
    cp "$TMP/$name.helm.yaml" "$FIX/$name.helm.yaml"
  fi
done
for f in "$CHART"/values/*.yaml; do
  name=$(basename "$f" .yaml)
  "$HELM" template ep-test "$CHART" -n tenant-a --set tenant=org-test -f "$f" > "$TMP/chart-$name.helm.yaml"
done

cd "$ROOT/api"
"$PYTHON" - "$TMP" "$FIX" "$CHART" <<'EOF'
import pathlib, sys
import yaml
from app.products.deploy import chart

tmp, fix, chart_dir = map(pathlib.Path, sys.argv[1:])
objs = lambda text: {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(text) if d}
bad = 0
def check(label, helm_text, py_objs):
    global bad
    helm, py = objs(helm_text), {(o["kind"], o["metadata"]["name"]): o for o in py_objs}
    if helm != py:
        bad += 1
        print(f"DIFF {label}: only helm {sorted(set(helm) - set(py))}, only python {sorted(set(py) - set(helm))}, "
              f"different {sorted(k for k in helm if k in py and helm[k] != py[k])}")
    else:
        print(f"same {label}: {len(py)} objects")
for values in sorted(tmp.glob("*.values.yaml")):
    name = values.name[: -len(".values.yaml")]
    helm_text = (tmp / f"{name}.helm.yaml").read_text()
    for kind in ("values", "helm"):
        committed = fix / f"{name}.{kind}.yaml"
        fresh = values if kind == "values" else tmp / f"{name}.helm.yaml"
        if not committed.exists() or list(yaml.safe_load_all(committed.read_text())) != list(yaml.safe_load_all(fresh.read_text())):
            bad += 1
            print(f"DIFF {name}: committed {committed.name} is out of date (run with --update)")
    check(f"scenario {name}", helm_text, chart.render((tmp / f"{name}.release").read_text(), "tenant-parity",
                                                      yaml.safe_load(values.read_text())))
for f in sorted((chart_dir / "values").glob("*.yaml")):
    vals = yaml.safe_load(f.read_text())
    vals["tenant"] = "org-test"
    check(f"chart template {f.name}", (tmp / f"chart-{f.stem}.helm.yaml").read_text(), chart.render("ep-test", "tenant-a", vals))
print(f"check-serving-parity: {bad} differences")
sys.exit(1 if bad else 0)
EOF

# 3. The console's in-browser copy (web/artifact/api) against the API, when node and esbuild are there.
if command -v node >/dev/null 2>&1; then
  "$PYTHON" -m tests.serving_scenarios --json > "$TMP/serving.json"
  node "$ROOT/web/artifact/check/serving-parity.mjs" "$TMP/serving.json" | tail -1 || {
    echo "check-serving-parity: the in-browser copy differs (or esbuild is missing: npm install in web/, or set ESBUILD_MODULE_DIR)"; exit 1; }
fi
