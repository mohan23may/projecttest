#!/usr/bin/env python3
"""Checks that every key our component values set exists in the upstream chart's default values (F.2, C.1).

Usage: check-chart-values.py [UPSTREAM_DIR]
Always: every per-model values file of our own vllm-endpoint chart (deploy/charts/vllm-endpoint/values/*.yaml) and the
console's golden serving values (api/tests/fixtures/serving/*.values.yaml, what the deployment wizard produces) may only
set keys the chart's values.yaml defines (docs/SERVING.md).
UPSTREAM_DIR holds <component>/values.yaml fetched at the pinned tag (scripts/validate-deploy.sh does this from
deploy/tests/upstream-chart-sources.txt). A key is reported when its parent map in the chart defaults is non-empty
and does not contain it; below an empty map, a null or a list in the defaults the chart takes free-form content,
so nothing is checked there. A key the chart documents only as a commented-out example (`# key:`) counts as known.
Both our shared values and every environment override are checked.
"""
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Subtrees passed through as free-form configuration or to a subchart with its own defaults.
FREE_FORM = {
    "jupyterhub": [("hub", "config")],                       # JupyterHub traitlets configuration
    "kube-prometheus-stack": [("kube-state-metrics",), ("grafana",)],   # subcharts
    "loki": [("loki", "limits_config")],                     # Loki configuration block
    "opentelemetry-collector": [("config",)],                # collector configuration
}


def unknown_keys(ours, theirs, path=()):
    if not isinstance(ours, dict) or not isinstance(theirs, dict) or not theirs:
        return []
    found = []
    for key, value in ours.items():
        here = path + (key,)
        if key not in theirs:
            found.append(here)
        else:
            found += unknown_keys(value, theirs[key], here)
    return found


def own_chart() -> tuple[int, int]:
    chart = ROOT / "deploy/charts/vllm-endpoint"
    defaults = yaml.safe_load((chart / "values.yaml").read_text())
    problems, checked = 0, 0
    files = sorted((chart / "values").glob("*.yaml")) + sorted((ROOT / "api/tests/fixtures/serving").glob("*.values.yaml"))
    for f in files:
        checked += 1
        for key in unknown_keys(yaml.safe_load(f.read_text()) or {}, defaults):
            problems += 1
            print(f"UNKNOWN {f.relative_to(ROOT)}: {'.'.join(map(str, key))} (not in vllm-endpoint values.yaml)")
    return problems, checked


def main(upstream_dir: str | None) -> int:
    problems, checked = own_chart()
    print(f"check-chart-values: vllm-endpoint: {checked} values files checked, {problems} unknown keys")
    if upstream_dir is None:
        return 1 if problems else 0
    upstream = pathlib.Path(upstream_dir)
    for comp_dir in sorted(upstream.iterdir()):
        defaults_file = comp_dir / "values.yaml"
        if not defaults_file.exists():
            continue
        text = defaults_file.read_text()
        defaults = yaml.safe_load(text) or {}
        ours_files = [ROOT / "deploy/components" / comp_dir.name / "values.yaml"]
        ours_files += sorted((ROOT / "deploy/environments").glob(f"*/values/{comp_dir.name}.yaml"))
        for f in ours_files:
            if not f.exists():
                continue
            checked += 1
            for key in unknown_keys(yaml.safe_load(f.read_text()) or {}, defaults):
                if any(key[: len(prefix)] == prefix for prefix in FREE_FORM.get(comp_dir.name, [])):
                    continue
                if re.search(rf"^\s*#\s*{re.escape(str(key[-1]))}:", text, re.MULTILINE):
                    continue  # documented as a commented-out example in the chart defaults
                problems += 1
                print(f"UNKNOWN {f.relative_to(ROOT)}: {'.'.join(map(str, key))} (not in {comp_dir.name} chart defaults)")
    print(f"check-chart-values: {checked} values files checked, {problems} unknown keys")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
