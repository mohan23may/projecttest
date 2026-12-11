"""Inference optimiser (docs/INFERENCE-OPTIMISER.md): facts provenance, KV-cache maths, sizing, presets, quantisation
recipes and the lm-eval gate, and the /v1/optimiser routes (roles, tenant isolation, apply)."""
import math
import re
from pathlib import Path

import pytest
import yaml

from app.products.deploy import manifests, planner
from app.products.optimiser import facts, kv, presets, quantize, recommend, sizing

from .conftest import ADMIN, APP, DEV, OTHER, as_user

ROOT = Path(__file__).resolve().parents[2]
SOURCE_KEYS = ("source", "registered_at", "sources", "url", "source_url")


def q(project):
    return {"project_id": project["id"]}


# ------------------------------------------------------------------------------------------------- facts

@pytest.mark.parametrize("name", ["vllm", "sglang", "trtllm", "quantization", "evaluation", "gateway"])
def test_every_facts_file_names_its_sources_with_tag_and_commit(name):
    src = facts.sources(name)
    assert src, name
    for s in src:
        assert s["tag"] and re.fullmatch(r"[0-9a-f]{40}", s["commit"]), s
        assert s["url"].startswith("https://github.com/"), s


def _unsourced(node, path, has, out):
    if isinstance(node, dict):
        has = has or any(k in node for k in SOURCE_KEYS)
        if ("value" in node or "default" in node or "default_rule" in node) and not has:
            out.append(path)
        for k, v in node.items():
            if k not in ("sources", "unverified"):
                _unsourced(v, f"{path}/{k}", has, out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _unsourced(v, f"{path}[{i}]", has, out)


@pytest.mark.parametrize("name", ["vllm", "sglang", "trtllm", "quantization", "evaluation", "gateway"])
def test_every_fact_has_a_source(name):
    out = []
    _unsourced(facts.load(name), name, False, out)
    assert out == []
    if name in facts.ENGINES:
        assert all(a.get("source") for a in facts.load(name)["args"].values())


def test_models_and_papers_cite_where_they_came_from():
    for mid, m in facts.load("models")["models"].items():
        assert m.get("config_source_url") or m.get("notes"), mid
    for p in facts.load("papers")["papers"]:
        assert re.fullmatch(r"\d{4}\.\d{4,5}", p["id"]) and p["url"] and (p.get("quote") or p.get("note")), p


# ------------------------------------------------------------------------------------------------- KV cache

def test_kv_formula_matches_every_recorded_model():
    checked = 0
    for mid, m in facts.load("models")["models"].items():
        arch = {**m, "id": mid}
        if m.get("kv_bytes_per_token_bf16") is None or not kv.known(arch):
            continue
        assert kv.kv_bytes_per_token(arch, 1, "bf16") == m["kv_bytes_per_token_bf16"], mid
        if "kv_bytes_per_token_bf16_full_layers_only" in m:
            assert kv.marginal_bytes_per_token(arch, 1, "bf16") == m["kv_bytes_per_token_bf16_full_layers_only"], mid
        checked += 1
    assert checked >= 20


def test_kv_heads_are_replicated_past_tensor_parallel():
    """vLLM keeps at least one KV head per rank (config/model.py:1919-1929), so beyond TP = KV heads the per-GPU cost
    stops falling; TensorRT-LLM divides."""
    small = facts.model_arch("qwen2.5-0.5b-instruct")                 # 2 KV heads
    assert small["kv_heads"] == 2
    assert kv.per_layer_bytes(small, 2) == kv.per_layer_bytes(small, 4) == kv.per_layer_bytes(small, 8)
    assert kv.per_layer_bytes(small, 1) == 2 * kv.per_layer_bytes(small, 2)
    assert "replicat" in " ".join(kv.describe(small, 4)["notes"]).lower()
    assert sizing.tp_order(small) == [1, 2, 4, 8] and sizing.tp_order({**small, "kv_heads": 1}) == [1, 2, 4, 8]


def test_sliding_window_layers_are_capped():
    oss = facts.model_arch("gpt-oss-20b")
    per = kv.per_layer_bytes(oss, 1, "bf16")
    assert kv.layers(oss) == (12, 12) and oss["sliding_window"] == 128
    assert kv.kv_bytes_for_sequence(oss, 100) == 24 * per * 100
    assert kv.kv_bytes_for_sequence(oss, 10_000) == 12 * per * 10_000 + 12 * per * 128


def test_mla_encoder_only_and_nvfp4():
    mla = {"id": "mla", "layers": 2, "kv_heads": 128, "head_dim": 128, "kv_lora_rank": 512, "qk_rope_head_dim": 64}
    assert kv.per_layer_bytes(mla, 8, "bf16") == (512 + 64) * 2           # not divided by TP
    assert kv.kv_bytes_per_token(facts.model_arch("bge-m3")) == 0
    llama = facts.model_arch("llama-3.1-8b-instruct")
    with pytest.raises(ValueError):
        kv.per_layer_bytes(llama, 1, "nvfp4", "vllm")
    e = 8 * 2 * 128
    assert kv.per_layer_bytes(llama, 1, "nvfp4", "trtllm") == math.ceil(e / 2) + math.ceil(e / 16)


# ------------------------------------------------------------------------------------------------- sizing

def test_sizing_shares_the_planner_and_chart_numbers():
    assert sizing.GPU_MEMORY_GB == planner.GPU_MEMORY_GB and sizing.GPU_MEMORY_GB["B200"] == 180
    assert manifests.gpu_memory_utilization(1) == 0.90 and manifests.gpu_memory_utilization(4) == 0.92
    s = sizing.size(facts.model_arch("llama-3.1-8b-instruct"), gpu="H100", precision="bf16", tp=1, avg_context=1000)
    assert s["gpu_memory_utilization"] == manifests.gpu_memory_utilization(1) and s["kv_cache_dtype"] == manifests.KV_CACHE_DTYPE


@pytest.mark.parametrize("model,precision,gpu,tp,kv_dtype", [
    ("llama-3.1-8b-instruct", "bf16", "H100", 1, "bf16"),
    ("llama-3.3-70b-instruct", "fp8", "H200", 1, "fp8"),
    ("llama-3.3-70b-instruct", "fp8", "B200", 1, "fp8"),
    ("llama-3.3-70b-instruct", "bf16", "H100", 4, "fp8"),
])
def test_sizing_goldens(model, precision, gpu, tp, kv_dtype):
    """Expected values from the rule itself: per GPU, HBM x gpu_memory_utilization - weights / TP - activation reserve;
    KV bytes per token = layers x max(1, kv_heads // TP) x 2 x head_dim x dtype bytes."""
    arch = facts.model_arch(model)
    ctx = 2000
    hbm = {"H100": 80, "H200": 141, "B200": 180}[gpu]
    frac = 0.92 if tp >= 4 else 0.90
    weights = arch["params_total_b"] * {"bf16": 2.0, "fp8": 1.0}[precision]
    per_gpu = hbm * frac - weights / tp - 4.0
    per_token = arch["layers"] * max(1, arch["kv_heads"] // tp) * 2 * arch["head_dim"] * {"bf16": 2, "fp8": 1}[kv_dtype]
    s = sizing.size(arch, gpu=gpu, precision=precision, tp=tp, avg_context=ctx, kv_dtype=kv_dtype)
    assert s["fits"] and s["weights_gb"] == round(weights, 2)
    assert s["kv_budget_gb"] == round(per_gpu * tp, 2)
    assert s["kv_bytes_per_token"] == per_token
    assert s["tokens_held"] == math.floor(per_gpu * 1e9 / per_token)
    assert s["max_concurrent"] == math.floor(per_gpu * 1e9 / (per_token * ctx))


def test_70b_bf16_does_not_fit_one_h100():
    s = sizing.size(facts.model_arch("llama-3.3-70b-instruct"), gpu="H100", precision="bf16", tp=1, avg_context=2000)
    assert not s["fits"] and "exceed" in s["reason"]
    chosen = sizing.choose(facts.model_arch("llama-3.3-70b-instruct"), gpu="H100", precision="bf16", avg_context=2000,
                           target_concurrency=32)
    assert chosen["tp"] == 4


def test_replicas_are_labelled_estimates():
    arch = facts.model_arch("llama-3.1-8b-instruct")
    s = sizing.size(arch, gpu="H100", precision="fp8", tp=1, avg_context=1300)
    r = sizing.replicas(arch=arch, sized=s, gpu="H100", rpm=6000, prompt_tokens=1000, output_tokens=300,
                        concurrency=sizing.expected_concurrency(6000, 300, 450, 40), max_num_seqs=256)
    assert r["replicas"] == max(r["by_throughput"], r["by_concurrency"]) >= 2
    assert "estimate until GuideLLM run" in r["throughput_basis"]


def test_plan_carries_kv_sizing_and_engine_settings(client, project):
    body = {"source": {"kind": "hf", "id": "Qwen/Qwen2.5-7B-Instruct"}, "tier": "dedicated", "gpu_type": "H100",
            "engine_settings": {"max_num_seqs": 128, "max_num_batched_tokens": 16384, "kv_cache_dtype": "fp8",
                                "max_model_len": 16384}}
    r = client.post("/v1/deployments/plan", params=q(project), json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["kv"]["available"] and p["kv"]["gpu_memory_utilization"] == 0.90 and p["kv"]["kv_cache_dtype"] == "fp8"
    args = p["serving"]["values"]["engine"]
    assert args["maxNumSeqs"] == 128 and args["maxNumBatchedTokens"] == 16384 and args["maxModelLen"] == 16384
    chart = next(m for m in p["manifests"] if m["kind"] == "Deployment")["yaml"]
    assert "--max-num-batched-tokens=16384" in chart and "--max-num-seqs=128" in chart and "--max-model-len=16384" in chart
    bad = [({"kv_cache_dtype": "fp4"}, 422), ({"max_model_len": 65536}, 422), ({"unknown": 1}, 422),
           ({"max_num_batched_tokens": 1_000_000}, 422)]
    for settings, code in bad:
        assert client.post("/v1/deployments/plan", params=q(project), headers=ADMIN,
                           json={**body, "engine_settings": settings}).status_code == code, settings
    serverless = client.post("/v1/deployments/plan", params=q(project), headers=ADMIN, json={
        "source": {"kind": "hf", "id": "Qwen/Qwen2.5-7B-Instruct"}, "tier": "serverless", "engine_settings": {"max_num_seqs": 8}})
    assert serverless.status_code == 422


# ------------------------------------------------------------------------------------------------- presets

def _bases(node, path, out):
    if isinstance(node, dict):
        if "basis" in node:
            out.append((path, node["basis"]))
        for k, v in node.items():
            _bases(v, f"{path}/{k}", out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _bases(v, f"{path}[{i}]", out)


def test_every_preset_value_has_a_basis():
    ps = presets.presets()
    assert list(ps) == list(presets.WORKLOADS)
    papers = {p["id"] for p in facts.load("papers")["papers"]}
    for w, p in ps.items():
        for part in ("load", "slo", "engine", "precision_rule", "speculative", "gateway", "default_model"):
            assert "basis" in p[part], (w, part)
        for name, flag in p["flags"].items():
            assert set(flag) >= {"value", "basis"}, (w, name)
        found = []
        _bases(p, w, found)
        for path, b in found:
            assert b["kind"] in presets.KINDS and b["ref"], path
            if b["kind"] == "paper":
                assert b["ref"].split()[0] in papers, path
    chat, batch = ps["chat"], ps["batch"]
    assert (chat["slo"]["ttft_p95_ms"], chat["slo"]["itl_p95_ms"]) == (450, 40) and chat["slo"]["basis"]["kind"] == "benchmark"
    assert (ps["long_context"]["slo"]["ttft_p95_ms"], ps["long_context"]["slo"]["itl_p95_ms"]) == (6000, 175)
    assert batch["speculative"]["method"] is None and batch["speculative"]["basis"]["ref"] == "2503.01840"
    assert ps["agents"]["gateway"]["tier"] == "priority" and ps["batch"]["gateway"]["sheddable"]
    assert any(s["plugin"] == "session-affinity-scorer" for s in ps["agents"]["gateway"]["scorers"])
    assert any(o["engine"] == "sglang" and o["basis"]["ref"] == "2312.07104" for o in ps["agents"]["engine"]["options"])


def test_scorers_exist_in_the_pinned_gateway():
    g = facts.load("gateway")
    known = set(g["llm_d_plugins"]["v0.3.0"]["plugins"]) | set(g["epp_config"]["v1.0.0"]["in_tree_plugins"]["value"])
    for p in presets.presets().values():
        for s in p["gateway"].get("scorers") or []:
            assert s["plugin"] in known, s
    with pytest.raises(KeyError):
        presets._scorer("made-up-scorer", 1)


def test_lanes_follow_the_epp_shedding_rule():
    """GIE v1.0.0 director.go: only priority < 0 is sheddable; 0 is never shed."""
    p = {k: v["objective_priority"] for k, v in presets.LANES.items()}
    assert p["priority"] > p["standard"] == 0 > p["background"] > p["batch"]
    assert all(v["sheddable"] == (p[k] < 0) for k, v in presets.LANES.items())
    text = (ROOT / "deploy/components/inference-reference/manifests/inference-pool.yaml").read_text()
    assert "priority < 0" in text and "never shed" in text


# ------------------------------------------------------------------------------------------------- quantisation

def test_recipes_use_llm_compressor_schemes_and_defaults():
    schemes = set(facts.load("quantization")["preset_schemes"]["all_names"]["value"])
    for precision, r in quantize.RECIPES.items():
        assert r["scheme"] in schemes, precision
    fp8 = quantize.recipe("fp8", "org/model")
    assert "FP8_DYNAMIC" in fp8["recipe"] and "oneshot" in fp8["recipe"] and "0.15.0" in fp8["tool"]
    gptq = quantize.recipe("w4a16", "org/model")
    assert "GPTQModifier" in gptq["recipe"] and "W4A16" in gptq["recipe"] and "num_calibration_samples=512" in gptq["recipe"]
    int8 = quantize.recipe("w8a8_int8", "org/model")
    assert "SmoothQuantModifier" in int8["recipe"] and any("0.6" in n for n in int8["notes"])
    assert quantize.recipe("bf16", "org/model")["recipe"] is None


def test_gate_tasks_are_the_perf_harness_tasks():
    harness = yaml.safe_load((ROOT / "perf/lm_eval/tasks.yaml").read_text())
    assert quantize.GATE_TASKS == harness["tasks"] and quantize.MAX_DIVERGENCE == harness["max_divergence"]
    assert quantize.LM_EVAL_VERSION == harness["lm_eval_version"]
    plan = quantize.eval_plan("https://ep.example.test", "m", "org/m")
    assert [t["name"] for t in plan["tasks"]] == [t["name"] for t in harness["tasks"]]
    assert all("base_url=https://ep.example.test/v1/" in t["command"] and "--log_samples" in t["command"] for t in plan["tasks"])
    assert {t["name"]: t["model_type"] for t in plan["tasks"]}["ifeval"] == "local-chat-completions"
    assert any("generate_until tasks only" in n for n in plan["notes"])


def test_onboarding_quantise_step_carries_the_recipe():
    from app.products.inference.onboarding import recipe_for
    out = recipe_for("fp8", "s3://bucket/model")
    assert out["preset_scheme"] == "FP8_DYNAMIC" and out["llm_compressor_version"] == "0.15.0"
    assert recipe_for("int4", "s3://bucket/model")["preset_scheme"] == "W4A16"
    assert recipe_for("none", "s3://bucket/model") == {"preset_scheme": None, "recipe": None}


# ------------------------------------------------------------------------------------------------- recommend

def test_recommend_engine_rules_and_trtllm_export():
    out = recommend.recommend("org-x", {"workload": "batch"})
    r = out["recommended"]
    assert r["engine"]["engine"] == "vllm" and r["speculative"]["method"] is None
    t = r["trtllm_export"]
    assert t["status"] == "export only — not deployable by this platform yet (NIM objects hardcode engine vllm)"
    assert "trtllm-serve" in t["command"] and "max_num_tokens" in t["extra_llm_api_options"]
    assert r["sizing"]["throughput_basis"].startswith("estimate until GuideLLM run")
    agents = recommend.recommend("org-x", {"workload": "agents"})["recommended"]
    assert any(o["engine"] == "sglang" for o in agents["engine"]["options"])


def test_recommend_precision_rule():
    arch = facts.model_arch("llama-3.1-8b-instruct")
    assert recommend.precision_for(arch, "H100", 20, "chat")[0] == "fp8"
    assert recommend.precision_for(arch, "H100", 1, "chat")[0] == "w4a16"
    assert recommend.precision_for(arch, "A100", 20, "chat")[0] == "w8a8_int8"
    assert recommend.precision_for(facts.model_arch("gpt-oss-20b"), "H100", 20, "chat")[0] == "mxfp4"


def test_recommend_price_comes_from_billing_or_is_null():
    from decimal import Decimal

    from app.adapters import billing
    out = recommend.price("org-x", "H100", 2, 1000)
    rate = billing.MockBilling().price_for("org-x", "gpu.H100.serving").unit_price
    assert Decimal(out["gpu_hour_rate"]) == rate
    assert Decimal(out["cost_per_mtok"]) == (rate * 2 / (Decimal(1000) * 3600 * Decimal("0.5") / 10 ** 6)).quantize(Decimal("0.0001"))
    old = billing._instance
    billing._instance = billing.NotBuiltBilling()
    try:
        none = recommend.price("org-x", "H100", 2, 1000)
    finally:
        billing._instance = old
    assert none["cost_per_mtok"] is None and none["reason"]


def test_cache_saving_null_without_a_token_price():
    from app.products.inference.usage import _cache_saving
    out = _cache_saving("org-x", {"dedicated.cache_read_input_tokens": 1000})
    assert out["saved"] is None and "GPU time" in out["saved_reason"]
    assert _cache_saving("org-x", {}) == {"saved": 0.0, "currency": None, "saved_reason": None}


# ------------------------------------------------------------------------------------------------- routes

def test_workloads_route(client):
    r = client.get("/v1/optimiser/workloads", headers=DEV)
    assert r.status_code == 200 and [w["workload"] for w in r.json()["items"]] == list(presets.WORKLOADS)
    assert client.get("/v1/optimiser/workloads").status_code == 401


def test_recommend_roles(client, project):
    ok = client.post("/v1/optimiser/recommend", params=q(project), json={"workload": "chat"}, headers=DEV)
    assert ok.status_code == 200, ok.text
    assert ok.json()["recommended"]["model"]["id"] == "llama-3.1-8b-instruct"
    assert client.post("/v1/optimiser/recommend", params=q(project), json={"workload": "chat"}, headers=ADMIN).status_code == 200
    denied = client.post("/v1/optimiser/recommend", params=q(project), json={"workload": "chat"}, headers=APP)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "role_not_allowed"
    from app import models as m
    from app.db import SessionLocal
    group = client.post("/v1/groups", json={"name": "Auditors", "member_emails": []}, headers=ADMIN).json()
    with SessionLocal() as db:                   # a viewer-only user, as tests/workloads_support.py adds one
        u = m.User(organisation_id=db.get(m.Group, group["id"]).organisation_id, email="auditor@harbourbank.test")
        db.add(u)
        db.flush()
        db.add(m.GroupMember(group_id=group["id"], user_id=u.id))
        db.commit()
    client.post(f"/v1/projects/{project['id']}/role-bindings",
                json={"principal_type": "group", "principal_id": group["id"], "role": "viewer"}, headers=ADMIN)
    viewer = client.post("/v1/optimiser/recommend", params=q(project), json={"workload": "chat"},
                         headers=as_user("auditor@harbourbank.test"))
    assert viewer.status_code == 403
    bad = [{"workload": "poetry"}, {"workload": "chat", "gpu": "A100"}, {"workload": "chat", "extra": 1},
           {"workload": "chat", "slo": {"ttft_p95_ms": 1}}]
    for body in bad:
        assert client.post("/v1/optimiser/recommend", params=q(project), json=body, headers=DEV).status_code == 422, body
    unknown = client.post("/v1/optimiser/recommend", params=q(project), json={"workload": "chat", "model": "acme/unknown-1b"},
                          headers=DEV)
    assert unknown.status_code == 422


def test_optimiser_tenant_isolation(client, project):
    for path, body in (("recommend", {"workload": "chat"}), ("apply", {"workload": "chat", "name": "iso"})):
        r = client.post(f"/v1/optimiser/{path}", params=q(project), json=body, headers=OTHER)
        assert r.status_code == 404, (path, r.text)
    assert client.get("/v1/deployments", params=q(project), headers=ADMIN).json()["items"] == []


def test_apply_creates_the_recommended_deployment(client, project):
    r = client.post("/v1/optimiser/apply", params=q(project), headers=DEV,
                    json={"workload": "chat", "name": "chat-opt", "gpu": "H100"})
    assert r.status_code == 201, r.text
    d, rec = r.json()["deployment"], r.json()["recommendation"]
    assert d["tier"] == "dedicated" and d["plan"]["gpu_type"] == "H100" and d["plan"]["precision"] == rec["precision"]["value"]
    rendered = {f["name"]: f["value"] for f in rec["flags"] if f["rendered"]}
    assert d["plan"]["engine_settings"]["max_num_seqs"] == rendered["max_num_seqs"]
    assert d["serving"]["values"]["engine"]["kvCacheDtype"] == rendered["kv_cache_dtype"]   # values list what differs from the chart
    chart = next(m for m in d["manifests"] if m["kind"] == "Deployment")["yaml"]
    assert f"--max-num-seqs={rendered['max_num_seqs']}" in chart and "--enable-chunked-prefill" in chart
    from app import models as m
    from app.db import SessionLocal
    with SessionLocal() as s:
        entry = s.query(m.AuditLog).filter_by(action="optimiser.apply", target=d["id"]).one()
    assert entry.actor == "dev@harbourbank.test" and entry.detail["after"]["workload"] == "chat"
    assert "messages" not in str(entry.detail) and "prompt" not in str(entry.detail).lower().replace("prompt_tokens", "")
    dup = client.post("/v1/optimiser/apply", params=q(project), headers=DEV, json={"workload": "chat", "name": "chat-opt"})
    assert dup.status_code == 409
    assert client.post("/v1/optimiser/apply", params=q(project), headers=APP,
                       json={"workload": "chat", "name": "app-opt"}).status_code == 403


def test_apply_refuses_what_it_cannot_deploy(client, project):
    emb = client.post("/v1/optimiser/apply", params=q(project), headers=DEV, json={"workload": "embeddings", "name": "emb"})
    assert emb.status_code == 422 and emb.json()["error"]["code"] == "not_deployable"
    low = client.post("/v1/optimiser/apply", params=q(project), headers=DEV,
                      json={"workload": "chat", "name": "quiet", "rpm": 1, "gpu": "H100"})
    assert low.status_code == 422 and low.json()["error"]["code"] == "quantise_first"
