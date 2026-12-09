#!/usr/bin/env python3
"""The air-gapped deployment profile (deploy/environments/profiles/airgapped) references no public registry or chart
repository, and its Zarf package carries every pinned chart.

Usage: check-airgapped.py                      check (CI; scripts/validate-deploy.sh runs it), exit 1 on any finding
       check-airgapped.py --rendered FILE...   also scan `helm template` output of platform-apps with the profile
       check-airgapped.py --write              regenerate the profile's chart-repository rewrites and zarf.yaml

What the profile deploys, and what is checked:
  1. The platform-apps catalogue merged with profile.yaml: every chart component's repoURL points at the internal
     Harbor chart mirror and the Git source at the internal Git server (versions stay the single pins in
     deploy/argocd/platform-apps/values.yaml).
  2. Every values file Argo CD hands a component (deploy/components/<c>/values.yaml, then the profile's
     values/<c>.yaml, then each environment's override), merged as Helm merges them, and every plain-manifest
     component: no string names a public registry, chart repository or source host, and no image repository
     lacks a registry host (which would mean Docker Hub).
  3. The tenant endpoint chart (deploy/charts/vllm-endpoint) defaults and per-model values.
  4. zarf.yaml lists every chart of the catalogue at its pinned version, and every image this repository pins.
zarf.yaml itself is the input of `zarf package create` on the connected side, so it names the public sources; it is
the one file in the profile that may.
"""
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROFILE = ROOT / "deploy/environments/profiles/airgapped"
CATALOGUE = ROOT / "deploy/argocd/platform-apps/values.yaml"
INTERNAL_HOSTS = {"harbor.platform.example", "git.platform.example"}
CHART_MIRROR = "harbor.platform.example/chart-mirror"
PUBLIC = re.compile(
    r"(?<![\w.-])(docker\.io|registry-1\.docker\.io|index\.docker\.io|hub\.docker\.com|ghcr\.io|quay\.io|gcr\.io|[a-z0-9-]+\.gcr\.io|"
    r"registry\.k8s\.io|k8s\.gcr\.io|nvcr\.io|helm\.ngc\.nvidia\.com|public\.ecr\.aws|mcr\.microsoft\.com|"
    r"github\.com|raw\.githubusercontent\.com|[a-z0-9-]+\.github\.io|huggingface\.co|pypi\.org|"
    r"(?:charts|helm)\.[a-z0-9.-]+\.(?:io|com|org|sh)|hub\.jupyter\.org)(?![\w-])")
IMAGE_KEYS = {"image", "repository"}
# Images the package carries besides the pinned engines (pinned_images): the ones this repository's manifests and
# values pin, and the default images of the bumped charts, each tag checked on its registry (docs/SERVING.md,
# Deployment profiles). `zarf dev find-images` over the charts completes the list before `zarf package create`.
IMAGES = [
    "docker.io/envoyproxy/ai-gateway-controller:v1.3.0",
    "docker.io/envoyproxy/ai-gateway-extproc:v1.3.0",
    "docker.io/envoyproxy/gateway:v1.10.0",
    "docker.io/grafana/loki:3.7.11",
    "docker.io/burakince/mlflow:3.16.0",
    "docker.io/jaegertracing/jaeger:2.23.0",
    "docker.io/kserve/kserve-controller:v0.21.0",
    "docker.io/otel/opentelemetry-collector-k8s:0.166.0",
    "ghcr.io/llm-d/llm-d-inference-scheduler:v0.3.0",
    "registry.k8s.io/lws/lws:v1.1.0",
    # Built by this repository's CI and pushed to the connected Harbor.
    "harbor.platform.example/inference/nemo-guardrails:0.25.0",
]


def merge(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        out = dict(a)
        for k, v in b.items():
            out[k] = merge(a.get(k), v) if k in a else v
        return out
    return b if b is not None else a


def load(p: pathlib.Path):
    return yaml.safe_load(p.read_text()) if p.exists() else None


def walk(v, path=()):
    if isinstance(v, dict):
        for k, x in v.items():
            yield from walk(x, (*path, str(k)))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from walk(x, (*path, str(i)))
    elif isinstance(v, str):
        yield path, v


def findings_in(doc, where: str) -> list[str]:
    out = []
    for path, s in walk(doc):
        m = PUBLIC.search(s)
        if m:
            out.append(f"{where}: {'.'.join(path)} = {s!r} names public host {m.group(1)}")
            continue
        key = path[-1] if path else ""
        if key in IMAGE_KEYS and "/" in s and not s.startswith(("$", "{")):
            host = s.split("/")[0]
            if "." not in host and ":" not in host and host != "localhost":
                out.append(f"{where}: {'.'.join(path)} = {s!r} has no registry host (resolves to Docker Hub)")
    return out


def chart_rewrites(catalogue: dict) -> dict:
    return {name: {"chart": {"repoURL": CHART_MIRROR}}
            for name, c in catalogue["components"].items() if c.get("chart")}


def zarf_chart(name: str, c: dict) -> dict:
    ch, repo = c["chart"], c["chart"]["repoURL"]
    entry = {"name": name, "namespace": c["namespace"], "releaseName": name}
    if repo.startswith("https://"):
        entry["helmRepository"] = {"url": repo, "name": ch["name"], "version": str(ch["version"])}
    else:
        entry["oci"] = {"url": f"oci://{repo.removeprefix('oci://')}/{ch['name']}", "ref": {"tag": str(ch["version"])}}
    return entry


def pinned_images() -> list[str]:
    """The engine images api/app/config.py pins (the public sources of the Harbor mirrors)."""
    cfg = (ROOT / "api/app/config.py").read_text()
    vllm = re.search(r'VLLM_VERSION = "([^"]+)"', cfg).group(1)
    sglang = re.search(r'SGLANG_VERSION = "([^"]+)"', cfg).group(1)
    return [f"docker.io/vllm/vllm-openai:{vllm}", f"docker.io/lmsysorg/sglang:{sglang}"]


def write_zarf(catalogue: dict) -> None:
    f = PROFILE / "zarf.yaml"
    head = f.read_text().split("# --- generated by scripts/check-airgapped.py --write")[0] if f.exists() else ""
    charts = [zarf_chart(n, c) for n, c in catalogue["components"].items() if c.get("chart")]
    pkg = {"apiVersion": "zarf.dev/v1beta1", "kind": "ZarfPackageConfig",
           "metadata": {"name": "platform-airgapped",
                        "description": "Charts and images of the platform pins, for an air-gapped install", "version": "0.1.0"},
           "components": [
               {"name": "platform-charts", "description": "Every chart pinned in deploy/argocd/platform-apps/values.yaml",
                "required": True, "charts": charts},
               {"name": "platform-images", "description": "Images the pins run, pushed to Harbor by mirror-resources",
                "required": True, "images": sorted(set(pinned_images() + IMAGES))},
           ]}
    f.write_text(head + "# --- generated by scripts/check-airgapped.py --write; do not edit below\n"
                 + yaml.safe_dump(pkg, sort_keys=False, width=200))


def check(write: bool, rendered: list[str]) -> int:
    catalogue = load(CATALOGUE)
    problems: list[str] = []
    profile_file = PROFILE / "profile.yaml"
    profile = load(profile_file) or {}
    want = chart_rewrites(catalogue)
    if write:
        write_zarf(catalogue)
        text = profile_file.read_text()
        head = text.split("# --- generated by scripts/check-airgapped.py --write")[0]
        body = yaml.safe_dump({"components": want}, sort_keys=True, width=200)
        profile_file.write_text(head + "# --- generated by scripts/check-airgapped.py --write; do not edit below\n" + body)
        profile = load(profile_file)
    # 1. catalogue + profile
    merged = merge(catalogue, profile)
    for name, c in merged["components"].items():
        if c.get("chart") and c["chart"]["repoURL"] != CHART_MIRROR:
            problems.append(f"profile.yaml: component {name} reads its chart from {c['chart']['repoURL']}, not {CHART_MIRROR}")
    host = re.sub(r"^https?://", "", merged["repoURL"]).split("/")[0]
    if host not in INTERNAL_HOSTS:
        problems.append(f"profile.yaml: repoURL {merged['repoURL']} is not the internal Git server")
    problems += findings_in({k: v for k, v in merged.items() if k != "components"}, "platform-apps values (airgapped)")
    for f in PROFILE.rglob("*.yaml"):
        if f.name != "zarf.yaml":
            for doc in yaml.safe_load_all(f.read_text()):
                problems += findings_in(doc, str(f.relative_to(ROOT)))
    # 2. component values as Argo CD merges them, and plain manifests
    envs = sorted(p.name for p in (ROOT / "deploy/environments").iterdir() if (p / "blueprint.yaml").exists())
    for name, c in merged["components"].items():
        base = load(ROOT / f"deploy/components/{name}/values.yaml") or {}
        prof = load(PROFILE / f"values/{name}.yaml") or {}
        for env in envs:
            v = merge(merge(base, prof), load(ROOT / f"deploy/environments/{env}/values/{name}.yaml") or {})
            problems += findings_in(v, f"{name} values ({env}, airgapped)")
        if c.get("path"):
            d = ROOT / c["path"]
            files = [d / "values.yaml"] if (d / "Chart.yaml").exists() else sorted(d.glob("*.yaml"))
            for f in files:
                for doc in yaml.safe_load_all(f.read_text()):
                    problems += findings_in(doc, str(f.relative_to(ROOT)))
    # 3. tenant endpoints
    for f in [ROOT / "deploy/charts/vllm-endpoint/values.yaml", *sorted((ROOT / "deploy/charts/vllm-endpoint/values").glob("*.yaml"))]:
        problems += findings_in(load(f), str(f.relative_to(ROOT)))
    # 4. zarf.yaml covers the pins
    zarf_file = PROFILE / "zarf.yaml"
    zarf = load(zarf_file) or {}
    charts = {ch["name"]: ch for comp in zarf.get("components", []) for ch in comp.get("charts", [])}
    images = {i for comp in zarf.get("components", []) for i in comp.get("images", [])}
    for name, c in catalogue["components"].items():
        if c.get("chart"):
            exp = zarf_chart(name, c)
            if charts.get(name) != exp:
                problems.append(f"zarf.yaml: chart {name} should be {exp}, found {charts.get(name)} (run --write)")
    for img in pinned_images() + IMAGES:
        if img not in images:
            problems.append(f"zarf.yaml: pinned image {img} is missing")
    for f in rendered:
        for doc in yaml.safe_load_all(pathlib.Path(f).read_text()):
            problems += findings_in(doc, f"rendered {pathlib.Path(f).name}")
    for p in problems:
        print("FAIL", p)
    n = len(catalogue["components"])
    print(f"check-airgapped: {n} components, {len(charts)} charts and {len(images)} images in zarf.yaml, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    files = args[args.index("--rendered") + 1:] if "--rendered" in args else []
    sys.exit(check("--write" in args, files))
