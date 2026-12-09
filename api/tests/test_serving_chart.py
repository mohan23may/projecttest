"""One serving definition (docs/SERVING.md): the console renders the vllm-endpoint chart, at the vLLM version pinned once.

Golden files in fixtures/serving/ are `helm template` outputs of deploy/charts/vllm-endpoint made by
scripts/check-serving-parity.sh --update; these tests compare the Python renderer with them without needing Helm.
"""
import pathlib
import re

import pytest
import yaml
from app import config
from app.products.deploy import chart, manifests, planner

from .conftest import ADMIN
from .serving_scenarios import NAMESPACE, SCENARIOS, plan_for

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "deploy/charts/vllm-endpoint"
FIX = pathlib.Path(__file__).parent / "fixtures/serving"


def org_of(project: dict) -> str:
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        return db.get(models.Project, project["id"]).organisation_id


def objects(docs) -> dict:
    """Normalised, order-insensitive: one entry per (kind, name), compared as parsed data."""
    return {(d["kind"], d["metadata"]["name"]): d for d in docs if d}


def test_vllm_version_is_pinned_once():
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    meta = yaml.safe_load((CHART / "Chart.yaml").read_text())
    assert values["image"]["tag"] == config.VLLM_VERSION, "chart image tag differs from api/app/config.py VLLM_VERSION"
    assert values["image"]["repository"] == config.VLLM_IMAGE_REPOSITORY
    assert meta["appVersion"] == config.VLLM_VERSION and meta["version"] == config.VLLM_CHART_VERSION
    # No other vLLM image tag hard-coded in the API.
    for f in (ROOT / "api/app").rglob("*.py"):
        if f.name != "config.py":
            assert not re.search(r"vllm-openai:v\d", f.read_text()), f"{f} pins its own vLLM image"


def test_chart_defaults_match_values_yaml():
    assert chart.DEFAULTS == yaml.safe_load((CHART / "values.yaml").read_text())


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_renderer_matches_helm_golden(name):
    _, s = plan_for(name)
    assert s["values"] == yaml.safe_load((FIX / f"{name}.values.yaml").read_text()), \
        "the wizard's chart values changed: run scripts/check-serving-parity.sh --update"
    helm = objects(yaml.safe_load_all((FIX / f"{name}.helm.yaml").read_text()))
    py = objects(chart.render(s["release"], NAMESPACE, s["values"]))
    assert py.keys() == helm.keys()
    for k in helm:
        assert py[k] == helm[k], k
    assert objects(s["objects"]) == helm


def test_scenarios_cover_the_serving_shapes():
    kinds = {n: {k for k, _ in objects(yaml.safe_load_all((FIX / f"{n}.helm.yaml").read_text()))} for n in SCENARIOS}
    assert "LeaderWorkerSet" in kinds["405b-multinode"] and "Deployment" not in kinds["405b-multinode"]
    assert "ScaledObject" in kinds["scale-to-zero"] and "ScaledObject" in kinds["70b-fp8-tp2"]
    route = objects(yaml.safe_load_all((FIX / "llmd-pool.helm.yaml").read_text()))[("HTTPRoute", "fleet-8b")]
    assert route["spec"]["rules"][0]["backendRefs"] == [
        {"group": "inference.networking.k8s.io", "kind": "InferencePool", "name": f"{NAMESPACE}-pool"}]
    so = objects(yaml.safe_load_all((FIX / "scale-to-zero.helm.yaml").read_text()))[("ScaledObject", "burst-8b")]
    assert so["spec"]["minReplicaCount"] == 0 and [t["name"] for t in so["spec"]["triggers"]] == [
        "waiting-requests", "ttft-p95", "gateway-requests"]
    lora = objects(yaml.safe_load_all((FIX / "lora-multi-adapter.helm.yaml").read_text()))[("Deployment", "support-bot")]
    args = lora["spec"]["template"]["spec"]["containers"][0]["args"]
    assert "--max-loras=8" in args and "--lora-modules=support-bot-v3=s3://adapters/org-parity/support-bot/v3" in args


def test_engine_flags_match_the_pinned_release():
    """vLLM v0.35: --disable-log-requests is gone (logging is opt-in), multi-node uses --nnodes/--node-rank/--master-addr."""
    for name in SCENARIOS:
        for o in yaml.safe_load_all((FIX / f"{name}.helm.yaml").read_text()):
            text = yaml.safe_dump(o)
            assert "--disable-log-requests" not in text and "--enable-log-requests" not in text and "ray" not in text.lower()
            assert f"vllm-openai:{config.VLLM_VERSION}" in text or o["kind"] != "Deployment"
    lws = objects(yaml.safe_load_all((FIX / "405b-multinode.helm.yaml").read_text()))[("LeaderWorkerSet", "chat-405b")]
    tpl = lws["spec"]["leaderWorkerTemplate"]
    leader = tpl["leaderTemplate"]["spec"]["containers"][0]["args"]
    worker = tpl["workerTemplate"]["spec"]["containers"][0]["args"]
    assert tpl["size"] == 2 and "--tensor-parallel-size=8" in leader and "--pipeline-parallel-size=2" in leader
    assert "--nnodes=$(LWS_GROUP_SIZE)" in leader and "--headless" not in leader and worker[-1] == "--headless"


def test_multinode_plan_matches_the_chart_template():
    """The planner's 405B plan gives the chart's own 405B H100 multi-node template."""
    _, s = plan_for("405b-multinode")
    mine = chart.merge(chart.DEFAULTS, s["values"])
    theirs = chart.merge(chart.DEFAULTS, yaml.safe_load((CHART / "values/llama-3.1-405b-instruct-h100-multinode.yaml").read_text()))
    for key in ("gpu", "resources", "shmSize", "engine", "streamer", "multiNode"):
        assert mine[key] == theirs[key], key


def test_planner_multinode_bounds():
    src = {"params_b": 405, "task": "chat", "engine": "vllm"}
    p = planner.plan(source=src, tier="dedicated", load={}, org_id="o", gpu_type="H100", precision="bf16")
    assert (p["tensor_parallel"], p["pipeline_parallel"], p["gpus_per_replica"], p["gpu_count"]) == (8, 2, 16, 16)
    assert any("LeaderWorkerSet of 2 nodes" in n for n in p["notes"])
    single = planner.plan(source=src, tier="dedicated", load={}, org_id="o", gpu_type="H200", precision="fp8")
    assert single["pipeline_parallel"] == 1 and single["tensor_parallel"] == 8
    # Too big even for 4 nodes of the chosen GPU: the planner moves to FP8 on H200, still multi-node.
    big = planner.plan(source={**src, "params_b": 2000}, tier="dedicated", load={}, org_id="o", gpu_type="H100", precision="bf16")
    assert big["gpu_type"] == "H200" and big["nodes_per_replica"] == 3
    with pytest.raises(ValueError, match="more than 4 nodes"):
        planner.plan(source={**src, "params_b": 6000}, tier="dedicated", load={}, org_id="o", gpu_type="H100", precision="bf16")
    with pytest.raises(ValueError, match="dedicated tier serves it across"):
        planner.plan(source={**src, "params_b": 2000}, tier="shared", load={}, org_id="o", gpu_type="H100", precision="bf16")
    # NIM containers keep the single-node rule.
    with pytest.raises(ValueError):
        planner.plan(source={**src, "params_b": 2000, "engine": "nim"}, tier="dedicated", load={}, org_id="o", gpu_type="H100", precision="bf16")


def test_chart_refusals_are_reproduced():
    base = {"tenant": "t", "model": {"servedName": "m", "uri": "s3://m"}}
    for over, msg in [({"tenant": ""}, "tenant is required"),
                      ({"multiNode": {"enabled": True}, "rollout": {"enabled": True}}, "single-node endpoints only"),
                      ({"multiNode": {"enabled": True, "size": 3}, "gpu": {"count": 8}, "engine": {"tensorParallelSize": 8, "pipelineParallelSize": 2}},
                       "must equal gpu.count x multiNode.size"),
                      ({"engine": {"extraArgs": ["--enable-log-requests"]}}, "never logged"),
                      ({"gateway": {"backend": "inferencePool"}}, "inferencePoolName is required")]:
        with pytest.raises(chart.ChartError, match=msg):
            chart.render("r", "ns", chart.merge(base, over))


def test_go_number_formatting():
    assert [chart.go(x) for x in (0.9, 3.0, 131072, 1000000, 0.00001, 0.01, 8)] == ["0.9", "3", "131072", "1e+06", "1e-05", "0.01", "8"]


def test_plan_api_returns_values_application_and_objects(client, project):
    body = {"source": {"kind": "hf", "id": "meta-llama/Llama-3.1-405B-Instruct"}, "tier": "dedicated", "gpu_type": "H100", "precision": "bf16"}
    r = client.post("/v1/deployments/plan", params={"project_id": project["id"]}, json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["tensor_parallel"], p["pipeline_parallel"], p["nodes_per_replica"]) == (8, 2, 2)
    s = p["serving"]
    assert s["chart"] == "vllm-endpoint" and s["chart_version"] == config.VLLM_CHART_VERSION and s["vllm_version"] == config.VLLM_VERSION
    assert s["values"]["multiNode"] == {"enabled": True} and s["values"]["engine"]["pipelineParallelSize"] == 2
    assert s["values"]["tenant"] == org_of(project)
    roles = [(m["kind"], m["role"]) for m in p["manifests"]]
    assert roles[:2] == [("Application", "gitops"), ("Values", "gitops")] and ("LeaderWorkerSet", "chart") in roles
    app = yaml.safe_load(p["manifests"][0]["yaml"])
    assert app["spec"]["source"] == {"repoURL": config.VLLM_CHART_REPOSITORY, "chart": "vllm-endpoint",
                                     "targetRevision": config.VLLM_CHART_VERSION,
                                     "helm": {"releaseName": s["release"], "valuesObject": s["values"]}}
    lws = yaml.safe_load(next(m["yaml"] for m in p["manifests"] if m["kind"] == "LeaderWorkerSet"))
    assert lws == chart.render(s["release"], s["namespace"], s["values"])[0]


def test_nim_objects_agree_with_the_chart_where_they_overlap(client, project):
    r = client.post("/v1/deployments/plan", params={"project_id": project["id"]}, headers=ADMIN,
                    json={"source": {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}, "tier": "shared", "gpu_type": "H100"}).json()
    assert r["serving"] is None
    svc = yaml.safe_load(next(m["yaml"] for m in r["manifests"] if m["kind"] == "NIMService"))
    d = chart.DEFAULTS
    assert svc["spec"]["expose"]["service"]["port"] == d["engine"]["port"]
    assert svc["spec"]["nodeSelector"] == {"nvidia.com/gpu.product": manifests.GPU_PRODUCT["H100"]} == {"nvidia.com/gpu.product": d["gpu"]["product"]}
    assert svc["spec"]["tolerations"] == d["tolerations"]
    assert svc["spec"]["labels"]["platform.example/tenant"] == org_of(project)
    assert svc["spec"]["labels"]["llm-d.ai/inference-pool"].endswith("-pool")
