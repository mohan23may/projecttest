"""Chart 0.3.0 serving modes (docs/SERVING.md): speculative decoding, SGLang, P/D disaggregation, expert parallel, tracing.

The P/D and expert-parallel modes render and are guarded here; they are not tested on GPUs.
"""
import json
import pathlib

import pytest
import yaml
from app import config
from app.products.deploy import chart, planner

from .conftest import ADMIN

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "deploy/charts/vllm-endpoint"
BASE = {"tenant": "t", "model": {"servedName": "m", "uri": "s3://m"}}
HF_8B = {"kind": "hf", "id": "meta-llama/Llama-3.1-8B-Instruct"}


def _render(over: dict) -> list[dict]:
    return chart.render("r", "ns", chart.merge(BASE, over))


def _container(objs: list[dict]) -> dict:
    return objs[0]["spec"]["template"]["spec"]["containers"][0]


def _values_file(name: str) -> dict:
    return yaml.safe_load((CHART / "values" / name).read_text())


def test_sglang_is_pinned_once():
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert values["sglang"]["image"] == {"repository": config.SGLANG_IMAGE_REPOSITORY, "tag": config.SGLANG_VERSION}
    assert values["engine"]["runtime"] == "vllm", "vLLM stays the default engine"
    for f in (ROOT / "api/app").rglob("*.py"):
        if f.name != "config.py":
            assert "sglang:v" not in f.read_text(), f"{f} pins its own SGLang image"


# ------------------------------------------------------------------ speculative decoding

@pytest.mark.parametrize("spec, want", [
    ({"method": "ngram", "numSpeculativeTokens": 4},
     {"method": "ngram", "num_speculative_tokens": 4, "prompt_lookup_min": 2, "prompt_lookup_max": 5}),
    ({"method": "eagle3", "draftModel": "s3://drafts/eagle3"},
     {"method": "eagle3", "model": "s3://drafts/eagle3", "num_speculative_tokens": 3}),
    ({"method": "mtp", "numSpeculativeTokens": 1}, {"method": "mtp", "num_speculative_tokens": 1}),
])
def test_speculative_config_json(spec, want):
    args = _container(_render({"engine": {"speculative": spec}}))["args"]
    sc = [a for a in args if a.startswith("--speculative-config=")]
    assert len(sc) == 1 and json.loads(sc[0].split("=", 1)[1]) == want


def test_speculative_refusals():
    with pytest.raises(chart.ChartError, match="draftModel is required for eagle3"):
        _render({"engine": {"speculative": {"method": "eagle3"}}})
    with pytest.raises(chart.ChartError, match="ngram, eagle3 or mtp"):
        _render({"engine": {"speculative": {"method": "medusa"}}})


def test_speculative_plan_api(client, project):
    pid = {"project_id": project["id"]}
    body = {"source": HF_8B, "tier": "dedicated", "gpu_type": "H100",
            "speculative": {"method": "eagle3", "draft_model": "s3://models/drafts/eagle3-8b"}}
    r = client.post("/v1/deployments/plan", params=pid, json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["speculative"] == {"method": "eagle3", "num_speculative_tokens": 3, "draft_model": "s3://models/drafts/eagle3-8b"}
    assert p["serving"]["values"]["engine"]["speculative"] == {"method": "eagle3", "draftModel": "s3://models/drafts/eagle3-8b"}
    assert any(n.startswith("Speculative decoding:") for n in p["notes"])
    plain = client.post("/v1/deployments/plan", params=pid, json={**body, "speculative": None}, headers=ADMIN).json()
    assert plain["gpu_count"] == p["gpu_count"] and plain["monthly_cost"] == p["monthly_cost"], "speculation does not change the price"
    for bad, code in [({**body, "tier": "shared"}, "speculative_not_available"),
                      ({**body, "speculative": {"method": "eagle3"}}, "invalid_request"),
                      ({**body, "speculative": {"method": "ngram", "draft_model": "s3://x/y"}}, "invalid_request")]:
        r = client.post("/v1/deployments/plan", params=pid, json=bad, headers=ADMIN)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, r.text
    for bad in [{"method": "medusa"}, {"method": "ngram", "num_speculative_tokens": 9}, {"method": "ngram", "x": 1}]:
        r = client.post("/v1/deployments/plan", params=pid, json={**body, "speculative": bad}, headers=ADMIN)
        assert r.status_code == 422, bad


def test_planner_refuses_speculation_off_dedicated_vllm():
    src = {"params_b": 8, "task": "chat", "engine": "vllm"}
    with pytest.raises(ValueError, match="dedicated tier with vLLM"):
        planner.plan(source=src, tier="shared", load={}, org_id="o", gpu_type="H100", precision=None, speculative={"method": "ngram"})
    with pytest.raises(ValueError, match="dedicated tier with vLLM"):
        planner.plan(source={**src, "engine": "nim"}, tier="dedicated", load={}, org_id="o", gpu_type="H100", precision=None,
                     speculative={"method": "ngram"})


# ------------------------------------------------------------------ SGLang

def test_sglang_flag_mapping():
    objs = chart.render("r", "ns", chart.merge(chart.merge(chart.DEFAULTS, _values_file("sglang-llama-3.1-8b-instruct-h100.yaml")), {"tenant": "t"}))
    c = _container(objs)
    assert c["name"] == "sglang" and c["command"] == ["sglang", "serve"]
    assert c["image"] == f"{config.SGLANG_IMAGE_REPOSITORY}:{config.SGLANG_VERSION}"
    a = c["args"]
    assert a[0].startswith("--model-path=") and "--tp-size=1" in a and "--max-running-requests=256" in a
    assert "--context-length=32768" in a and not any(x.startswith("--mem-fraction-static") for x in a)
    assert "--enable-metrics" in a and "--disable-radix-cache" not in a       # radix (prefix) cache on by default
    assert not any(x.startswith(("--tensor-parallel-size", "--enable-prefix")) for x in a)
    assert {e["name"] for e in c["env"]} == {"HF_HUB_OFFLINE"}
    so = next(o for o in objs if o["kind"] == "ScaledObject")
    assert "sglang:num_queue_reqs" in so["spec"]["triggers"][0]["metadata"]["query"]
    assert "sglang:time_to_first_token_seconds_bucket" in so["spec"]["triggers"][1]["metadata"]["query"]
    off = _container(_render({"engine": {"runtime": "sglang", "prefixCaching": False, "chunkedPrefill": False, "kvCacheDtype": "fp8"}}))
    assert {"--disable-radix-cache", "--chunked-prefill-size=-1", "--kv-cache-dtype=fp8_e4m3"} <= set(off["args"])


@pytest.mark.parametrize("over", [{"lora": {"enabled": True}}, {"tracing": {"enabled": True}},
                                  {"engine": {"speculative": {"method": "ngram"}}}, {"engine": {"extraArgs": ["--log-requests"]}},
                                  {"engine": {"extraArgs": ["--log-req"]}}, {"engine": {"extraArgs": ["--log-requests=true"]}},
                                  {"engine": {"extraArgs": ["--log_requests"]}},
                                  {"engine": {"quantization": "marlin-ish"}}, {"engine": {"kvCacheDtype": "fp8_inc"}},
                                  {"engine": {"runtime": "tgi"}}])
def test_sglang_refusals(over):
    with pytest.raises(chart.ChartError):
        _render(chart.merge({"engine": {"runtime": "sglang"}}, over))


# ------------------------------------------------------------------ P/D disaggregation and expert parallel

def test_pd_disaggregation_renders():
    for role, kv_role in (("prefill", "kv_producer"), ("decode", "kv_consumer")):
        objs = chart.render("r", "ns", chart.merge(chart.merge(chart.DEFAULTS, _values_file(f"pd-{role}-llama-3.1-70b-instruct-h200.yaml")), {"tenant": "t"}))
        d = objs[0]
        c = _container(objs)
        assert d["spec"]["template"]["metadata"]["labels"]["llm-d.ai/role"] == role
        kv = json.loads(next(a for a in c["args"] if a.startswith("--kv-transfer-config=")).split("=", 1)[1])
        assert kv == {"kv_connector": "NixlConnector", "kv_role": kv_role}
        assert {"name": "nixl", "containerPort": 5600} in c["ports"]
        assert c["resources"]["limits"]["rdma/rdma_shared_device_a"] == "1" and c["securityContext"]["capabilities"]["add"] == ["IPC_LOCK"]
        assert {e["name"] for e in c["env"]} >= {"VLLM_NIXL_SIDE_CHANNEL_HOST", "VLLM_NIXL_SIDE_CHANNEL_PORT"}


@pytest.mark.parametrize("over, msg", [
    ({}, "needs RDMA"),
    ({"rdma": {"enabled": True}, "lwsVersion": "v0.11.0"}, "LeaderWorkerSet 0.11.1"),
    ({"rdma": {"enabled": True}, "role": "both"}, "prefill or decode"),
    ({"rdma": {"enabled": True}, "kvConnector": "LMCacheConnectorV1"}, "only NixlConnector"),
])
def test_pd_guards(over, msg):
    with pytest.raises(chart.ChartError, match=msg):
        _render({"disaggregation": {"enabled": True, **over}})


def test_expert_parallel_renders_and_checks_the_gpu_count():
    v = chart.merge(chart.merge(chart.DEFAULTS, _values_file("ep-qwen3-30b-a3b-instruct-h200.yaml")), {"tenant": "t"})
    a = _container(chart.render("r", "ns", v))["args"]
    assert "--enable-expert-parallel" in a and "--data-parallel-size=8" in a
    with pytest.raises(chart.ChartError, match=r"must equal gpu\.count"):
        _render({"gpu": {"count": 4}, "engine": {"expertParallel": {"enabled": True, "dataParallelSize": 8}}})


# ------------------------------------------------------------------ tracing

def test_tracing_is_off_by_default_and_prompt_safe_when_on():
    c = _container(_render({}))
    assert not any("otlp" in a for a in c["args"]) and not any(e["name"].startswith("OTEL_") for e in c["env"])
    on = _container(_render({"tracing": {"enabled": True, "detailedTraces": ["model", "worker"]}}))
    a = on["args"]
    assert "--otlp-traces-endpoint=http://$(HOST_IP):4317" in a
    i = a.index("--collect-detailed-traces")
    assert a[i + 1:i + 3] == ["model", "worker"]
    with pytest.raises(chart.ChartError, match="model, worker or all"):
        _render({"tracing": {"enabled": True, "detailedTraces": ["prompts"]}})


# ------------------------------------------------------------------ time per output token (console metrics)

def test_deployment_metrics_show_time_per_output_token(client, project):
    """TPOT / inter-token latency comes from the engine histogram through the telemetry adapter; the console counts
    no tokens. vLLM deployments report it; a NIM container does not (no vllm: metrics)."""
    from app.adapters.telemetry import ITL_METRIC, MockTelemetry

    from .conftest import OTHER
    pid = {"project_id": project["id"]}
    items = client.get("/v1/models", params={**pid, "source": "catalogue", "limit": 100}, headers=ADMIN).json()["items"]
    version = next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]["id"]
    d = client.post("/v1/deployments", params=pid, headers=ADMIN, json={
        "name": "tpot-8b", "source": {"kind": "model_version", "id": version}, "tier": "dedicated", "gpu_type": "H100"})
    assert d.status_code == 201, d.text
    d = d.json()
    m = client.get(f"/v1/deployments/{d['id']}/metrics", params=pid, headers=ADMIN).json()
    s = d["serving"]
    want = MockTelemetry().token_latency(s["namespace"], s["release"], 0, 1)
    assert m["engine_latency"] == {"metric": ITL_METRIC, **want} and 12 <= want["itl_p50_ms"] <= 30
    assert client.get(f"/v1/deployments/{d['id']}/metrics", params=pid, headers=OTHER).status_code == 404
    nim = client.post("/v1/deployments", params=pid, headers=ADMIN, json={
        "name": "nim-8b", "source": {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}, "tier": "dedicated"}).json()
    assert client.get(f"/v1/deployments/{nim['id']}/metrics", params=pid, headers=ADMIN).json()["engine_latency"] is None


def test_prometheus_token_latency_query():
    import httpx
    from app.adapters.telemetry import PrometheusTelemetry
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.params["query"])
        v = "0.021" if "0.5," in req.url.params["query"] else "0.04"
        return httpx.Response(200, json={"status": "success", "data": {"result": [{"metric": {}, "value": [1, v]}]}})
    t = PrometheusTelemetry(url="http://prom.test", transport=httpx.MockTransport(handler), token="")
    assert t.token_latency("tenant-a", "chat-8b", 0, 3600) == {"itl_p50_ms": 21, "itl_p95_ms": 40}
    assert 'vllm:inter_token_latency_seconds_bucket{namespace="tenant-a",model_name="chat-8b"}[3600s]' in seen[0]
    empty = PrometheusTelemetry(url="http://prom.test", token="", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"status": "success", "data": {"result": []}})))
    assert empty.token_latency("tenant-a", "chat-8b", 0, 3600) is None


# ------------------------------------------------------------------ fixes against the pinned engine sources

def test_sglang_omits_what_sglang_computes():
    """SGLang's --mem-fraction-static means weights + KV pool, not vLLM's whole-GPU share: it is passed only when the
    SGLang value is set. --context-length and --max-running-requests likewise (sglang facts)."""
    a = _container(_render({"engine": {"runtime": "sglang", "gpuMemoryUtilization": 0.95, "maxNumSeqs": 64, "maxModelLen": 4096}}))["args"]
    assert not any(x.startswith(("--mem-fraction-static", "--max-running-requests", "--context-length")) for x in a)
    a = _container(_render({"engine": {"runtime": "sglang"},
                            "sglang": {"memFractionStatic": 0.8, "maxRunningRequests": 64, "contextLength": 4096}}))["args"]
    assert {"--mem-fraction-static=0.8", "--max-running-requests=64", "--context-length=4096"} <= set(a)
    a = _container(_render({"engine": {"runtime": "sglang", "quantization": "w8a8_fp8", "kvCacheDtype": "fp8_e5m2"}}))["args"]
    assert "--quantization=w8a8_fp8" in a and "--kv-cache-dtype=fp8_e5m2" in a
    # Other prefixes of SGLang flags are fine.
    assert "--log-level=info" in _container(_render({"engine": {"runtime": "sglang", "extraArgs": ["--log-level=info"]}}))["args"]


def test_vllm_chunked_prefill_is_never_turned_off():
    """vLLM v0.35.0 warns that disabling chunked prefill on a model that supports it may break; the chart only turns it on."""
    on = _container(_render({}))["args"]
    off = _container(_render({"engine": {"chunkedPrefill": False}}))["args"]
    assert "--enable-chunked-prefill" in on and "--enable-prefix-caching" in on
    assert not any("chunked-prefill" in x for x in off) and "--enable-prefix-caching" in off


@pytest.mark.parametrize("rank, ok", [(16, True), (64, True), (320, True), (512, True), (24, False), (1024, False), (16.5, False)])
def test_lora_rank_is_a_vllm_choice(rank, ok):
    over = {"lora": {"enabled": True, "maxLoraRank": rank}}
    if ok:
        assert f"--max-lora-rank={rank}" in _container(_render(over))["args"]
    else:
        with pytest.raises(chart.ChartError, match="max-lora-rank choices"):
            _render(over)


def test_platform_lora_rank_is_a_vllm_choice():
    from app.products.optimiser import facts
    assert config.VLLM_MAX_LORA_RANK in facts.engine_arg("vllm", "max_lora_rank")["choices"]
    for f in (CHART / "values").glob("*.yaml"):
        r = (_values_file(f.name).get("lora") or {}).get("maxLoraRank")
        assert r is None or r in facts.engine_arg("vllm", "max_lora_rank")["choices"], f.name


def test_vllm_quantization_is_a_vllm_method():
    assert "--quantization=fp8" in _container(_render({"engine": {"quantization": "fp8"}}))["args"]
    assert "--quantization=compressed-tensors" in _container(_render({"engine": {"quantization": "compressed-tensors"}}))["args"]
    for bad in ("bitsandbytes", "gguf", "int4"):          # not methods at v0.35.0
        with pytest.raises(chart.ChartError, match="not a vLLM v0.35.0 --quantization method"):
            _render({"engine": {"quantization": bad}})


@pytest.mark.parametrize("arg", ["--enable-log-requests", "--enable-log-req", "--enable-log-", "--enable_log_requests",
                                 "--enable-log-requests=true"])
def test_vllm_request_logging_refused_in_any_spelling(arg):
    with pytest.raises(chart.ChartError, match="never logged"):
        _render({"engine": {"extraArgs": [arg]}})
    assert "--no-enable-log-requests" in _container(_render({"engine": {"extraArgs": ["--no-enable-log-requests"]}}))["args"]


def test_max_num_batched_tokens_renders_only_when_set():
    assert not any(x.startswith("--max-num-batched-tokens") for x in _container(_render({}))["args"])
    assert "--max-num-batched-tokens=16384" in _container(_render({"engine": {"maxNumBatchedTokens": 16384}}))["args"]


def test_chart_choice_lists_match_the_facts():
    """The Helm template carries the same choice lists the Python renderer reads from the facts files."""
    import re
    tpl = (CHART / "templates/_helpers.tpl").read_text()
    lists = [re.findall(r'"([^"]+)"', m) for m in re.findall(r"\(list ((?:\"[^\"]+\" ?){6,})\)", tpl)]
    assert chart.vllm_quantization_methods() in lists
    assert chart.sglang_quantization_methods() in lists and chart.sglang_kv_cache_dtypes() in lists
    ranks = " ".join(map(str, chart.vllm_lora_ranks()))
    assert f"(list {ranks})" in tpl


def test_deployment_metrics_show_speculative_acceptance(client, project):
    """Acceptance rate = accepted / draft tokens (vLLM v1/spec_decode/metrics.py:200), through the telemetry adapter,
    only on deployments with speculative decoding."""
    from app.adapters.telemetry import SPEC_METRICS, MockTelemetry

    from .conftest import OTHER
    pid = {"project_id": project["id"]}
    items = client.get("/v1/models", params={**pid, "source": "catalogue", "limit": 100}, headers=ADMIN).json()["items"]
    version = next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]["id"]
    d = client.post("/v1/deployments", params=pid, headers=ADMIN, json={
        "name": "spec-8b", "source": {"kind": "model_version", "id": version}, "tier": "dedicated", "gpu_type": "H100",
        "speculative": {"method": "ngram", "num_speculative_tokens": 3}}).json()
    m = client.get(f"/v1/deployments/{d['id']}/metrics", params=pid, headers=ADMIN).json()
    want = MockTelemetry().spec_decode(d["serving"]["namespace"], d["serving"]["release"], 0, 1)
    assert m["speculative"] == {"method": "ngram", "metrics": list(SPEC_METRICS.values()), **want}
    assert want["acceptance_rate"] == round(want["accepted_tokens"] / want["draft_tokens"], 4)
    assert 0.4 <= want["acceptance_rate"] <= 0.75 and want == MockTelemetry().spec_decode(
        d["serving"]["namespace"], d["serving"]["release"], 5, 9)                  # deterministic
    assert client.get(f"/v1/deployments/{d['id']}/metrics", params=pid, headers=OTHER).status_code == 404
    plain = client.post("/v1/deployments", params=pid, headers=ADMIN, json={
        "name": "plain-8b", "source": {"kind": "model_version", "id": version}, "tier": "dedicated", "gpu_type": "H100"}).json()
    assert client.get(f"/v1/deployments/{plain['id']}/metrics", params=pid, headers=ADMIN).json()["speculative"] is None


def test_prometheus_spec_decode_query():
    import httpx
    from app.adapters.telemetry import PrometheusTelemetry
    seen = []
    values = {"accepted_tokens_total": "600", "draft_tokens_total": "1000", "drafts_total": "250"}

    def handler(req: httpx.Request) -> httpx.Response:
        q = req.url.params["query"]
        seen.append(q)
        v = next(x for k, x in values.items() if f"spec_decode_num_{k}" in q)
        return httpx.Response(200, json={"status": "success", "data": {"result": [{"metric": {}, "value": [1, v]}]}})
    t = PrometheusTelemetry(url="http://prom.test", transport=httpx.MockTransport(handler), token="")
    assert t.spec_decode("tenant-a", "chat-8b", 0, 3600) == {"acceptance_rate": 0.6, "mean_acceptance_length": 3.4,
                                                             "draft_tokens": 1000, "accepted_tokens": 600}
    assert 'sum(increase(vllm:spec_decode_num_accepted_tokens_total{namespace="tenant-a",model_name="chat-8b"}[3600s]))' in seen
    empty = PrometheusTelemetry(url="http://prom.test", token="", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"status": "success", "data": {"result": []}})))
    assert empty.spec_decode("tenant-a", "chat-8b", 0, 3600) is None
