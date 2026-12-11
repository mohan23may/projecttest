"""Representative plans for the serving parity check (docs/SERVING.md).

Each scenario runs the real planner and manifests.serving, so the chart values here are exactly what the wizard
produces. api/tests/fixtures/serving/<name>.values.yaml holds those values and <name>.helm.yaml what `helm template`
renders from the vllm-endpoint chart with them; scripts/check-serving-parity.sh regenerates both (needs Helm) and
api/tests/test_serving_chart.py compares the Python renderer with the Helm output.

    python -m tests.serving_scenarios <dir>     # writes <name>.values.yaml for every scenario (run from api/)
    python -m tests.serving_scenarios --json    # inputs and outputs for web/artifact/check/serving-parity.mjs
"""
import json
import pathlib
import sys

import yaml
from app.products.deploy import manifests, planner

TENANT, NAMESPACE, CLUSTER = "org-parity", "tenant-parity", "gpu-cluster-1"


def _src(name: str, params: float, uri: str, **extra) -> dict:
    return {"kind": "model_version", "id": f"v-{name}", "name": name, "task": "chat", "model_ref": uri, "params_b": params,
            "active_params_b": None, "engine": "vllm", "lora": False, "base_model": None, "serverless_name": None, **extra}


# name: (deployment name, source, tier, load, gpu_type, precision, min_replicas set through PATCH or None)
SCENARIOS = {
    # Llama 3.1 8B on one H100: one fixed replica.
    "8b-h100": ("chat-8b", _src("llama-3-1-8b-v1", 8, "s3://models/meta-llama/Llama-3.1-8B-Instruct"), "dedicated",
                {"requests_per_minute": 60}, "H100", None, None),
    # Llama 3.1 70B at FP8, tensor parallel 2 on H100 (on H200 it fits one GPU), autoscaled on load.
    "70b-fp8-tp2": ("chat-70b", _src("llama-3-1-70b-v1", 70, "s3://models/meta-llama/Llama-3.1-70B-Instruct"), "dedicated",
                    {"requests_per_minute": 600, "output_tokens": 400}, "H100", "fp8", None),
    # Llama 3.1 405B at BF16 on H100: two 8-GPU nodes per replica (values/llama-3.1-405b-instruct-h100-multinode.yaml).
    "405b-multinode": ("chat-405b", _src("llama-3-1-405b-v1", 405, "s3://models/meta-llama/Llama-3.1-405B-Instruct"), "dedicated",
                       {"requests_per_minute": 60}, "H100", "bf16", None),
    # A LoRA version: the base model plus its adapter, 8 adapters resident and more loaded at run time.
    "lora-multi-adapter": ("support-bot", _src("support-bot-v3", 8, "s3://adapters/org-parity/support-bot/v3", lora=True,
                                               base_model="s3://models/meta-llama/Llama-3.1-8B-Instruct"),
                           "dedicated", {"requests_per_minute": 60}, "H200", None, None),
    # The shared tier: replicas behind the project's llm-d InferencePool.
    "llmd-pool": ("fleet-8b", _src("llama-3-1-8b-v1", 8, "s3://models/meta-llama/Llama-3.1-8B-Instruct"), "shared",
                  {"requests_per_minute": 3000, "output_tokens": 400}, "H100", None, None),
    # Autoscaling 0..2: idles at zero replicas and wakes on gateway traffic.
    "scale-to-zero": ("burst-8b", _src("llama-3-1-8b-v1", 8, "s3://models/meta-llama/Llama-3.1-8B-Instruct"), "dedicated",
                      {"requests_per_minute": 2000, "output_tokens": 400}, "H100", None, 0),
    # Speculative decoding with an EAGLE-3 draft head on a dedicated deployment (chart engine.speculative).
    "8b-eagle3": ("fast-8b", _src("llama-3-1-8b-v1", 8, "s3://models/meta-llama/Llama-3.1-8B-Instruct"), "dedicated",
                  {"requests_per_minute": 60}, "H100", None, None),
    # The optimiser's flags (POST /v1/optimiser/apply): batch-shaped engine settings rendered through the chart.
    "8b-optimised": ("batch-8b", _src("llama-3-1-8b-v1", 8, "s3://models/meta-llama/Llama-3.1-8B-Instruct"), "dedicated",
                     {"requests_per_minute": 600, "prompt_tokens": 1000, "output_tokens": 500}, "H200", "fp8", None),
}
# Wizard options per scenario, as POST /v1/deployments/plan takes them.
SPECULATIVE = {"8b-eagle3": {"method": "eagle3", "num_speculative_tokens": 3,
                             "draft_model": "s3://models/drafts/llama-3.1-8b-instruct-eagle3"}}
ENGINE_SETTINGS = {"8b-optimised": {"max_num_seqs": 1024, "max_num_batched_tokens": 16384, "kv_cache_dtype": "fp8",
                                    "max_model_len": 16384}}


def plan_for(name: str) -> tuple[dict, dict]:
    dep, source, tier, load, gpu, prec, lo = SCENARIOS[name]
    p = planner.plan(source=source, tier=tier, load=load, org_id=TENANT, gpu_type=gpu, precision=prec,
                     speculative=SPECULATIVE.get(name), engine_settings=ENGINE_SETTINGS.get(name))
    if lo is not None:
        p["min_replicas"] = lo
    return p, manifests.serving(tier=tier, name=dep, namespace=NAMESPACE, tenant=TENANT, cluster=CLUSTER, source=source, plan=p)


def as_json() -> dict:
    """Each scenario's inputs (tier, name, source, plan) and the API's serving definition, plus the chart's own per-model
    templates rendered by the API, for the in-browser copy to reproduce."""
    from app.products.deploy import chart
    cases = {}
    for name, (dep, source, tier, *_rest) in SCENARIOS.items():
        p, s = plan_for(name)
        cases[name] = {"input": {"tier": tier, "name": dep, "namespace": NAMESPACE, "tenant": TENANT, "cluster": CLUSTER,
                                 "source": source, "plan": p}, "serving": s}
    root = pathlib.Path(__file__).resolve().parents[2] / "deploy/charts/vllm-endpoint/values"
    for f in sorted(root.glob("*.yaml")):
        values = {**yaml.safe_load(f.read_text()), "tenant": "org-test"}
        cases[f"chart:{f.name}"] = {"serving": {"release": "ep-test", "namespace": "tenant-a", "values": values,
                                               "objects": chart.render("ep-test", "tenant-a", values)}}
    return {"defaults": chart.DEFAULTS, "cases": cases}


def main(out: str) -> None:
    d = pathlib.Path(out)
    d.mkdir(parents=True, exist_ok=True)
    for name in SCENARIOS:
        s = plan_for(name)[1]
        (d / f"{name}.values.yaml").write_text(yaml.safe_dump(s["values"], sort_keys=False))
        (d / f"{name}.release").write_text(s["release"])


if __name__ == "__main__":
    if sys.argv[1] == "--json":
        print(json.dumps(as_json(), default=str))
    else:
        main(sys.argv[1])
