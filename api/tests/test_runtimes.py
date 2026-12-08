"""Runtime connections (app/adapters/runtimes.py): vLLM, llm-d, NVIDIA Dynamo, Triton, NIM and NeMo (Helix).

Each runtime is emulated with httpx.MockTransport using the routes, response shapes and metric names its project
documents. `test_runtimes_live.py` runs the same checks against real servers.
"""
import json

import httpx
import pytest

from app import config
from app.adapters import gateway as gw, runtimes as rt

from .conftest import DEV
from .test_usage import base_version, by, clock, q  # noqa: F401  (clock is a fixture)
from .test_ledger import collect


def fake(kind: str, cached: int | None = 3, healthy: bool = True):
    """A server that answers like the given runtime."""
    metrics = {
        "vllm": 'vllm:prompt_tokens_total{model_name="m"} 10\nvllm:generation_tokens_total 5\nvllm:prefix_cache_hits_total 3\n'
                'vllm:prefix_cache_queries_total 10\nvllm:time_to_first_token_seconds_bucket{le="0.1"} 1\n'
                'vllm:num_requests_running 0\nvllm:num_requests_waiting 0\n',
        "llm-d": "vllm:prompt_tokens_total 1\nvllm:generation_tokens_total 1\nvllm:num_requests_running 0\nvllm:num_requests_waiting 0\n",
        "dynamo": "dynamo_frontend_requests_total 2\ndynamo_frontend_input_tokens_total 9\ndynamo_frontend_output_tokens_total 4\n"
                  "dynamo_frontend_time_to_first_token_seconds_count 2\ndynamo_frontend_inflight_requests 0\n",
        "triton": 'nv_inference_request_success{model="m",version="1"} 4\nnv_inference_count{model="m"} 4\n'
                  'nv_inference_queue_duration_us{model="m"} 120\n',
        "nim": "prompt_tokens_total 7\ngeneration_tokens_total 3\ntime_to_first_token_seconds_sum 0.2\nnum_requests_running 0\n",
    }
    health = {"vllm": "/health", "llm-d": "/health/ready", "dynamo": "/health", "triton": "/v2/health/ready",
              "nim": "/v1/health/ready", "nemo": "/apis/customization/v2/healthz"}
    seen = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.headers.get("authorization")))
        path = req.url.path
        if path == health[kind]:
            return httpx.Response(200 if healthy else 503, json={"status": "ok"})
        if path == "/v1/models" and kind != "nemo":
            return httpx.Response(200, json={"object": "list", "data": [{"id": "Qwen/Qwen2.5-0.5B-Instruct", "object": "model"}]})
        if path in ("/metrics", "/v1/metrics") and kind in metrics:
            return httpx.Response(200, text="# HELP x\n" + metrics[kind])
        if path == "/version" and kind == "vllm":
            return httpx.Response(200, json={"version": "0.34.0"})
        if path == "/v1/metadata" and kind == "nim":
            return httpx.Response(200, json={"modelInfo": [{"shortName": "llama-3.1-8b-instruct"}]})
        if path == "/v2" and kind == "triton":
            return httpx.Response(200, json={"name": "triton", "version": "2.60.0"})
        if path == "/v1/chat/completions" and req.method == "POST":
            body = json.loads(req.content)
            usage = {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}
            if cached is not None:
                usage["prompt_tokens_details"] = {"cached_tokens": cached}
            return httpx.Response(200, json={"id": "c1", "object": "chat.completion", "model": body["model"],
                                             "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi there"},
                                                          "finish_reason": "stop"}], "usage": usage})
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handle), seen


@pytest.mark.parametrize("kind", ["vllm", "llm-d", "dynamo", "triton", "nim"])
def test_probe_and_chat_each_serving_runtime(kind):
    transport, _ = fake(kind)
    c = rt.RuntimeClient(kind, "http://runtime", transport=transport)
    p = c.probe()
    assert p.reachable and p.healthy and p.error is None
    assert p.models == ["Qwen/Qwen2.5-0.5B-Instruct"]
    assert not p.metrics_missing or kind == "llm-d"            # the router's EPP metrics live on another port
    res = c.chat([{"role": "user", "content": "hello"}])
    assert (res.input_tokens, res.cache_read_input_tokens, res.output_tokens, res.content) == (9, 3, 5, "hi there")
    assert res.model == "Qwen/Qwen2.5-0.5B-Instruct" and res.cached_reported


def test_nemo_is_probed_but_does_not_chat():
    transport, _ = fake("nemo")
    c = rt.RuntimeClient("nemo", "http://helix:8080", transport=transport)
    p = c.probe()
    assert p.healthy and p.health_path == "/apis/customization/v2/healthz" and p.models == []
    with pytest.raises(rt.RuntimeError_):
        c.chat([{"role": "user", "content": "x"}], model="m")


def test_missing_cached_tokens_is_reported_as_not_reported():
    transport, _ = fake("vllm", cached=None)    # vLLM without --enable-prompt-tokens-details
    res = rt.RuntimeClient("vllm", "http://r", transport=transport).chat([{"role": "user", "content": "x"}])
    assert (res.input_tokens, res.cache_read_input_tokens, res.cached_reported) == (12, 0, False)


def test_unhealthy_and_unreachable():
    transport, _ = fake("vllm", healthy=False)
    p = rt.RuntimeClient("vllm", "http://r", transport=transport).probe()
    assert p.reachable and not p.healthy

    def down(req):
        raise httpx.ConnectError("connection refused")
    p = rt.RuntimeClient("vllm", "http://r", transport=httpx.MockTransport(down)).probe()
    assert not p.reachable and "ConnectError" in p.error


def test_key_is_sent_as_bearer_and_read_from_the_environment(monkeypatch):
    monkeypatch.setattr(config, "RUNTIME_URLS", "nim=https://integrate.example/v1,foo=http://ignored")
    monkeypatch.setattr(config, "RUNTIME_KEY_ENVS", "nim=TEST_NIM_KEY")
    monkeypatch.setenv("TEST_NIM_KEY", "nvapi-test")
    transport, seen = fake("nim")
    assert rt.configured() == {"nim": "https://integrate.example/v1"}      # unknown kinds are ignored
    rt.RuntimeClient.from_config("nim", transport).chat([{"role": "user", "content": "x"}])
    assert all(h == "Bearer nvapi-test" for _, _, h in seen)


def test_unknown_kind_and_unconfigured(monkeypatch):
    with pytest.raises(ValueError):
        rt.RuntimeClient("nat", "http://x")                     # the NeMo Agent Toolkit is not a connected runtime
    monkeypatch.setattr(config, "RUNTIME_URLS", "")
    with pytest.raises(rt.RuntimeError_):
        rt.RuntimeClient.from_config("vllm")


def test_operator_route_lists_runtimes(client, monkeypatch):
    monkeypatch.setattr(config, "RUNTIME_URLS", "vllm=http://127.0.0.1:9")    # nothing listens on port 9
    r = client.get("/v1/internal/runtimes", headers={"X-Operator-Key": "dev-operator-key"})
    assert r.status_code == 200
    body = r.json()
    assert body["runtimes"][0]["kind"] == "vllm" and body["runtimes"][0]["reachable"] is False
    assert "nat" not in body["known_kinds"] and {"vllm", "llm-d", "dynamo", "triton", "nim", "nemo"} == set(body["known_kinds"])
    assert client.get("/v1/internal/runtimes", headers=DEV).status_code == 403


def test_playground_through_a_runtime_feeds_usage(client, project, clock):
    """GATEWAY_ADAPTER=openai: a playground chat is answered by the runtime, and its token counts reach the usage page."""
    transport, seen = fake("vllm", cached=4)
    gw._instance = gw.OpenAIGateway(client=rt.RuntimeClient("vllm", "http://vllm", transport=transport))
    gw._instance.clock = clock
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "real", "gpu_type": "H200"}, headers=DEV).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(project), json={"model_version_id": base_version(client, project)},
                headers=DEV)
    r = client.post("/v1/playground/chat", params=q(project), json={"endpoint_id": ep["id"],
                                                                     "messages": [{"role": "user", "content": "hello"}]}, headers=DEV)
    assert r.status_code == 200, r.text
    assert r.json()["choices"][0]["message"]["content"] == "hi there" and r.json()["runtime"] == "vllm"
    assert ("POST", "/v1/chat/completions", None) in seen
    clock.t += 60
    collect(client)
    lines = client.get("/v1/usage", params=q(project, **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}),
                       headers=DEV).json()["lines"]
    tokens = {l["meter"]: l["quantity"] for l in by(lines, resource_name="real") if l["unit"] == "tokens"}
    assert tokens == {"input_tokens": 8, "cache_read_input_tokens": 4, "output_tokens": 5}


def test_runtime_errors_reach_the_caller_as_502(client, project, clock):
    def broken(req):
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        return httpx.Response(500, text="engine crashed")
    gw._instance = gw.OpenAIGateway(client=rt.RuntimeClient("vllm", "http://vllm", transport=httpx.MockTransport(broken)))
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "real", "gpu_type": "H200"}, headers=DEV).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(project), json={"model_version_id": base_version(client, project)},
                headers=DEV)
    r = client.post("/v1/playground/chat", params=q(project), json={"endpoint_id": ep["id"],
                                                                     "messages": [{"role": "user", "content": "hello"}]}, headers=DEV)
    assert r.status_code == 502 and r.json()["error"]["code"] == "runtime_error"
