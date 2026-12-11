"""The data plane against vLLM v0.35.0's request surface (commit 4cc0dd4c; facts/vllm_parsers.json, docs/SERVING.md):
sampling parameters with vLLM's bounds, logprobs, `n`, structured outputs, reasoning, engine-parsed tool calls with
the gateway's parsers as fallback, image parts for vision models, legacy /completions, the per-organisation
cache_salt, per-request priority, and the chart values that go with them (reasoning and tool parsers, multimodal
limits, scheduling policy, HTTPRoute paths). Also the InferenceObjective apiVersion at GIE v1.0.0.
"""
import json

import httpx
import pytest
import yaml

from app.adapters import gateway as gw, runtimes as rt
from app.adapters.gateway_dataplane import InferenceRequest
from app.products.deploy import chart, manifests
from app.products.inference import catalogue, formats
from app.products.optimiser import facts

from .conftest import ADMIN
from .inference_helpers import BASE, bearer, chat, clock, dedicated, new_key, q, rival, signup  # noqa: F401

GPT = "gpt-oss-20b"
WEATHER = {"type": "function", "function": {"name": "get_weather", "parameters": {
    "type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}


def ready(client, project):
    signup(client, project)
    return new_key(client, project)


def content(r):
    assert r.status_code == 200, r.text
    return r.json()["choices"][0]["message"]["content"]


# ---- 1. sampling parameters -------------------------------------------------------------------------------------

def test_sampling_parameters_reach_the_engine_and_change_the_reply(client, project, clock):
    """The playground's sliders (temperature, top_p) take effect: the mock engine echoes what it received."""
    key = ready(client, project)
    plain = content(chat(client, key))
    warm = content(chat(client, key, temperature=0.7, top_p=0.9, top_k=40, min_p=0.05, seed=7,
                        presence_penalty=0.5, frequency_penalty=-0.5))
    assert plain == "Mock reply from llama-3.1-8b-instruct (2 words received)."
    assert warm.endswith("[temperature=0.7, top_p=0.9, top_k=40, min_p=0.05, seed=7, presence_penalty=0.5, "
                         "frequency_penalty=-0.5]")
    assert content(chat(client, key, temperature=1.3)) != content(chat(client, key, temperature=0.2))
    # stop strings end the reply where they first appear
    r = chat(client, key, stop=["(2"]).json()["choices"][0]
    assert r["message"]["content"] == "Mock reply from llama-3.1-8b-instruct" and r["finish_reason"] == "stop"
    # max_completion_tokens wins over max_tokens (chat_completion/protocol.py:716-718)
    assert chat(client, key, max_tokens=50, max_completion_tokens=3).json()["usage"]["completion_tokens"] == 3


@pytest.mark.parametrize("body,param", [
    ({"temperature": 2.5}, "temperature"), ({"temperature": -0.1}, "temperature"), ({"top_p": 0}, "top_p"),
    ({"top_p": 1.2}, "top_p"), ({"top_k": -2}, "top_k"), ({"top_k": 1.5}, "top_k"), ({"min_p": 1.5}, "min_p"),
    ({"presence_penalty": 2.1}, "presence_penalty"), ({"frequency_penalty": -3}, "frequency_penalty"),
    ({"repetition_penalty": 0}, "repetition_penalty"), ({"seed": 2 ** 63}, "seed"),
    ({"stop": ["a", "b", "c", "d", "e"]}, "stop"), ({"stop": [""]}, "stop"), ({"logit_bias": {"abc": 1}}, "logit_bias"),
    ({"n": 2, "temperature": 0}, "n"), ({"n": 9, "temperature": 1}, "n"), ({"top_logprobs": 3}, "top_logprobs"),
    ({"logprobs": True, "top_logprobs": 21}, "top_logprobs"), ({"max_completion_tokens": 0}, "max_completion_tokens"),
    ({"reasoning_effort": "extreme"}, "reasoning_effort"), ({"guided_json": {"type": "object"}}, "guided_json"),
    ({"priority": -100}, "priority"), ({"cache_salt": "a/b"}, "cache_salt"), ({"cache_salt": "x" * 129}, "cache_salt"),
])
def test_out_of_range_values_are_refused_as_vllm_refuses_them(client, project, clock, body, param):
    key = ready(client, project)
    r = chat(client, key, **body)
    assert r.status_code == 400, (body, r.text)
    assert r.json()["error"]["param"] == param


def test_logit_bias_is_clamped_and_greedy_n_is_one(client, project, clock):
    req = formats.from_chat({"model": "m", "messages": [{"role": "user", "content": "x"}], "logit_bias": {"42": 250, "7": -300},
                             "top_k": -1, "n": 1, "temperature": 0}, None)
    assert req.sampling == {"temperature": 0, "top_k": -1, "logit_bias": {"42": 100.0, "7": -100.0}, "n": 1}


def test_logprobs_and_n_choices(client, project, clock):
    key = ready(client, project)
    r = chat(client, key, logprobs=True, top_logprobs=3, temperature=0.8).json()
    lp = r["choices"][0]["logprobs"]["content"]
    words = r["choices"][0]["message"]["content"].split(" ")
    assert [t["token"].strip() for t in lp] == words
    assert all(len(t["top_logprobs"]) == 3 and t["top_logprobs"][0]["token"] == t["token"] and t["logprob"] <= 0 for t in lp)
    assert lp == chat(client, key, logprobs=True, top_logprobs=3, temperature=0.8).json()["choices"][0]["logprobs"]["content"]
    assert chat(client, key).json()["choices"][0]["logprobs"] is None
    many = chat(client, key, n=3, temperature=0.9).json()
    assert [c["index"] for c in many["choices"]] == [0, 1, 2]
    assert len({c["message"]["content"] for c in many["choices"]}) == 3
    single = chat(client, key, temperature=0.9).json()["usage"]["completion_tokens"]
    assert many["usage"]["completion_tokens"] > 2 * single
    # streamed logprobs ride on each content chunk
    with client.stream("POST", f"{BASE}/chat/completions", headers=bearer(key), json={
            "model": "llama-3.1-8b-instruct", "messages": [{"role": "user", "content": "hi"}], "stream": True, "logprobs": True}) as s:
        chunks = [json.loads(line[6:]) for line in s.iter_lines() if line.startswith("data: {")]
    assert any(c["choices"] and c["choices"][0].get("logprobs") for c in chunks)


# ---- 2. structured outputs --------------------------------------------------------------------------------------

def test_structured_outputs_kinds_and_sizes(client, project, clock):
    key = ready(client, project)
    assert content(chat(client, key, structured_outputs={"choice": ["positive", "negative"]})) == "positive"
    assert content(chat(client, key, structured_outputs={"regex": r"\d{3}"})) == "mock"     # constrained by the engine
    assert content(chat(client, key, structured_outputs={"grammar": 'root ::= "yes" | "no"'})) == "mock"
    j = chat(client, key, structured_outputs={"json": {"type": "object", "properties": {"ok": {"type": "boolean"}}}})
    assert json.loads(content(j)) == {"ok": True}
    assert json.loads(content(chat(client, key, structured_outputs={"json_object": True}))) == {"reply": "Mock reply from llama-3.1-8b-instruct."}
    # response_format overrides structured_outputs, as vLLM's structured_outputs_from_response_format does
    req = formats.from_chat({"model": "m", "messages": [{"role": "user", "content": "x"}], "structured_outputs": {"regex": "a+"},
                             "response_format": {"type": "json_object"}}, None)
    assert req.structured == {"json_object": True}
    for bad in ({"regex": "a", "choice": ["a"]}, {"choice": []}, {"choice": ["x" * 1025]}, {"regex": "a" * 4097},
                {"json": {"type": "object", "description": "x" * 70_000}}, {"grammar": ""}, {"bogus": 1},
                {"json": {"type": "nope"}}):
        r = chat(client, key, structured_outputs=bad)
        assert r.status_code == 400, (bad, r.text)
    r = chat(client, key, structured_outputs={"choice": ["a"]}, tools=[WEATHER],
             tool_choice={"type": "function", "function": {"name": "get_weather"}})
    assert r.status_code == 400 and "not both" in r.json()["error"]["message"]


# ---- 3. reasoning -----------------------------------------------------------------------------------------------

def test_reasoning_effort_and_reasoning_field(client, project, clock):
    key = ready(client, project)
    m = chat(client, key, model=GPT, reasoning_effort="high").json()["choices"][0]["message"]
    assert m["reasoning"] == "Thinking at high effort about 2 words." and m["content"].startswith("Mock reply")
    hidden = chat(client, key, model=GPT, reasoning_effort="high", include_reasoning=False).json()
    assert "reasoning" not in hidden["choices"][0]["message"]
    assert hidden["usage"]["completion_tokens"] == chat(client, key, model=GPT, reasoning_effort="high").json()["usage"]["completion_tokens"]
    assert "reasoning" not in chat(client, key, model="llama-3.1-8b-instruct", reasoning_effort="high").json()["choices"][0]["message"]
    resp = client.post(f"{BASE}/responses", headers=bearer(key), json={"model": GPT, "input": "Why?", "reasoning": {"effort": "low"}}).json()
    assert resp["output"][0]["type"] == "reasoning" and resp["usage"]["output_tokens_details"]["reasoning_tokens"] > 0


def test_catalogue_parsers_are_registered_in_vllm():
    reg = facts.load("vllm_parsers")
    tools, reasoning = set(reg["tool_call_parsers"]["names"]), set(reg["reasoning_parsers"]["names"])
    assert len(tools) == 60 and len(reasoning) == 44
    for name, d in catalogue.SERVING_DEFAULTS.items():
        assert d["tool_parser"] in tools, name
        assert d["reasoning_parser"] is None or d["reasoning_parser"] in reasoning, name
    assert catalogue.SERVING_DEFAULTS["openai/gpt-oss-120b"] == {"tool_parser": "openai", "reasoning_parser": "openai_gptoss", "vision": False}
    assert catalogue.SERVING_DEFAULTS["nvidia/nemotron-3-super-120b-a12b"]["reasoning_parser"] == "nemotron_v3"
    assert catalogue.serving_defaults("s3://models/openai/gpt-oss-20b")["reasoning_parser"] == "openai_gptoss"
    assert set(catalogue.SERVING_DEFAULTS) >= {n for n, p in catalogue.CATALOGUE_PROVENANCE.items() if p["card"]["task"] == "chat"}


# ---- 4. tool calling --------------------------------------------------------------------------------------------

def test_engine_parsed_tool_calls_with_the_gateway_parser_as_fallback(client, project, clock):
    key = ready(client, project)
    r = chat(client, key, model=GPT, text="Weather?", tools=[WEATHER]).json()["choices"][0]
    assert r["finish_reason"] == "tool_calls" and json.loads(r["message"]["tool_calls"][0]["function"]["arguments"]) == {"city": "mock"}
    # An engine without --tool-call-parser returns raw text: the gateway's own parser reads it.
    req = InferenceRequest(model="m", messages=[{"role": "user", "content": "x"}], tools=[{"name": "f", "parameters": {}}])
    raw = {"id": "1", "text": '<tool_call>{"name": "f", "arguments": {"a": 1}}</tool_call>', "finish_reason": "stop",
           "tool_parser": "hermes"}
    f = formats.finish(raw, req)
    assert f["finish_reason"] == "tool_calls" and f["tool_calls"][0]["arguments"] == {"a": 1}
    engine = {**raw, "text": None, "tool_calls": [{"name": "g", "arguments": {}}]}
    assert formats.finish(engine, req)["tool_calls"][0]["name"] == "g"


# ---- 5. HTTPRoute: customer paths only -------------------------------------------------------------------------

BASEV = {"tenant": "t", "model": {"servedName": "m", "uri": "s3://m"}}


def _objs(over):
    return {o["kind"]: o for o in chart.render("r", "ns", chart.merge(BASEV, over))}


def test_http_route_never_forwards_lora_admin_or_dev_routes():
    o = _objs({"lora": {"enabled": True, "runtimeUpdates": True}})
    env = o["Deployment"]["spec"]["template"]["spec"]["containers"][0]["env"]
    assert {"name": "VLLM_ALLOW_RUNTIME_LORA_UPDATING", "value": "True"} in env
    matches = o["HTTPRoute"]["spec"]["rules"][0]["matches"]
    assert {m["path"]["type"] for m in matches} == {"Exact"}
    paths = [m["path"]["value"] for m in matches]
    assert paths == list(chart.CUSTOMER_PATHS)
    for admin in facts.load("vllm_parsers")["lora_admin_routes"]["paths"] + ["/sleep", "/reset_prefix_cache", "/v1"]:
        assert admin not in paths
    for bad in (["/v1/load_lora_adapter"], ["/v1"], []):
        with pytest.raises(chart.ChartError, match="gateway.paths"):
            chart.render("r", "ns", chart.merge(BASEV, {"gateway": {"paths": bad}}))


def test_golden_routes_and_pool_route_are_exact(client):
    import pathlib
    fix = pathlib.Path(__file__).parent / "fixtures/serving"
    for f in fix.glob("*.helm.yaml"):
        for o in yaml.safe_load_all(f.read_text()):
            if o and o["kind"] == "HTTPRoute":
                assert [m["path"]["value"] for m in o["spec"]["rules"][0]["matches"]] == list(chart.CUSTOMER_PATHS), f.name
    pool_route = yaml.safe_load(next(m["yaml"] for m in manifests.llmd_objects("x", "ns", "ns-pool", 0) if m["kind"] == "HTTPRoute"))
    assert [m["path"]["value"] for m in pool_route["spec"]["rules"][0]["matches"]] == list(chart.CUSTOMER_PATHS)


# ---- chart values: reasoning, tools, multimodal, scheduling ---------------------------------------------------

def _args(over):
    return _objs(over)["Deployment"]["spec"]["template"]["spec"]["containers"][0]["args"]


def test_chart_renders_parsers_limits_and_scheduling_policy():
    a = _args({"reasoning": {"parser": "openai_gptoss"}, "tools": {"autoToolChoice": True, "parser": "openai"},
               "multimodal": {"limitMmPerPrompt": {"image": 4}}, "engine": {"schedulingPolicy": "priority"}})
    assert {"--reasoning-parser=openai_gptoss", "--enable-auto-tool-choice", "--tool-call-parser=openai",
            '--limit-mm-per-prompt={"image":4}', "--scheduling-policy=priority"} <= set(a)
    plain = _args({})
    assert not any(x.startswith(("--reasoning-parser", "--tool-call-parser", "--enable-auto-tool", "--limit-mm", "--scheduling"))
                   for x in plain)
    for over, msg in [({"reasoning": {"parser": "gptoss"}}, "reasoning.parser"), ({"tools": {"autoToolChoice": True}}, "needs tools.parser"),
                      ({"tools": {"parser": "llama3"}}, "tools.parser"), ({"engine": {"schedulingPolicy": "lifo"}}, "schedulingPolicy"),
                      ({"multimodal": {"limitMmPerPrompt": {"pdf": 1}}}, "limitMmPerPrompt"),
                      ({"engine": {"runtime": "sglang"}, "reasoning": {"parser": "qwen3"}}, "sglang maps only")]:
        with pytest.raises(chart.ChartError, match=msg):
            chart.render("r", "ns", chart.merge(BASEV, over))


def test_chart_template_lists_match_the_parser_registries():
    import pathlib
    tpl = (pathlib.Path(chart.__file__).resolve().parents[4] / "deploy/charts/vllm-endpoint/templates/_helpers.tpl").read_text()
    reg = facts.load("vllm_parsers")
    assert "(list " + " ".join(f'"{n}"' for n in reg["tool_call_parsers"]["names"]) + ")" in tpl
    assert "(list " + " ".join(f'"{n}"' for n in reg["reasoning_parsers"]["names"]) + ")" in tpl


def test_deployments_get_their_model_family_parsers():
    src = {"kind": "model_version", "id": "v", "name": "x", "task": "chat", "model_ref": "s3://models/openai/gpt-oss-20b",
           "params_b": 21, "engine": "vllm", "lora": False, "base_model": None}
    plan = {"tensor_parallel": 1, "gpu_type": "H100", "replicas": 1}
    v = manifests.endpoint_values(tier="dedicated", release="r", tenant="t", source=src, plan=plan, pool=None)
    assert v["tools"] == {"autoToolChoice": True, "parser": "openai"} and v["reasoning"] == {"parser": "openai_gptoss"}
    vl = manifests.endpoint_values(tier="dedicated", release="r", tenant="t", plan=plan, pool=None,
                                   source={**src, "model_ref": "Qwen/Qwen2.5-VL-7B-Instruct", "task": "vision"})
    assert vl["multimodal"] == {"limitMmPerPrompt": {"image": 4}} and vl["tools"]["parser"] == "hermes"
    unknown = manifests.endpoint_values(tier="dedicated", release="r", tenant="t", plan=plan, pool=None,
                                        source={**src, "model_ref": "s3://models/acme/house-model"})
    assert "tools" not in unknown and "reasoning" not in unknown
    v = manifests.endpoint_values(tier="dedicated", release="r", tenant="t", source=src, pool=None,
                                  plan={**plan, "engine_settings": {"scheduling_policy": "priority"}})
    assert v["engine"]["schedulingPolicy"] == "priority"


# ---- 6. cache_salt: tenant isolation of the prefix cache --------------------------------------------------------

def test_cache_salt_keeps_organisations_apart_on_the_shared_pool(client, project, clock):
    key = ready(client, project)
    other = rival(client)
    text = " ".join(f"w{i}" for i in range(80))                          # several prefix-cache blocks
    first = chat(client, key, text=text).json()["usage"]["prompt_tokens_details"]["cached_tokens"]
    again = chat(client, key, text=text).json()["usage"]["prompt_tokens_details"]["cached_tokens"]
    assert first == 0 and again > 0                                       # the same organisation reuses its blocks
    theirs = chat(client, other["key"], text=text).json()["usage"]["prompt_tokens_details"]["cached_tokens"]
    assert theirs == 0                                                    # another organisation never hits them
    # A customer cannot choose a salt that lands in another organisation's cache: theirs is bound to their org.
    mine = chat(client, key, text=text + " salted", cache_salt="shared-secret").json()
    stolen = chat(client, other["key"], text=text + " salted", cache_salt="shared-secret").json()
    assert mine["usage"]["prompt_tokens_details"]["cached_tokens"] == 0
    assert stolen["usage"]["prompt_tokens_details"]["cached_tokens"] == 0
    g = gw.get_gateway()
    salt = g.cache_salt("org-a")
    assert len(salt) == 43 and not set(salt) & set("@/\\\x00") and salt != g.cache_salt("org-b")
    assert g.cache_salt("org-a", "x") != g.cache_salt("org-b", "x")


# ---- 7. multimodal ----------------------------------------------------------------------------------------------

IMG = "data:image/png;base64,iVBORw0KGgo="


def _vision(text="What is this?", n=1, url=IMG):
    return [{"role": "user", "content": [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": url}}] * n}]


def test_image_parts_only_for_vision_models(client, project, clock):
    key = ready(client, project)
    assert chat(client, key).status_code == 200                           # the gateway holds the published pool
    g = gw.get_gateway()
    g.serverless_models["qwen2.5-vl-7b-instruct"] = {"type": "chat", "rpm": 600, "tpm": 200_000, "pool_tpm": 2_000_000,
                                                     "price_output": 0.2, "tool_parser": "hermes", "reasoning_parser": None,
                                                     "vision": True}
    post = lambda model, msgs: client.post(f"{BASE}/chat/completions", headers=bearer(key), json={"model": model, "messages": msgs})
    r = post("llama-3.1-8b-instruct", _vision())
    assert r.status_code == 400 and r.json()["error"]["code"] == "model_not_multimodal"
    ok = post("qwen2.5-vl-7b-instruct", _vision())
    assert ok.status_code == 200, ok.text
    assert ok.json()["usage"]["prompt_tokens"] > post("qwen2.5-vl-7b-instruct", [{"role": "user", "content": "What is this?"}]).json()["usage"]["prompt_tokens"]
    assert post("qwen2.5-vl-7b-instruct", _vision(n=5)).status_code == 400
    assert post("qwen2.5-vl-7b-instruct", _vision(url="http://insecure.example/x.png")).status_code == 400
    assert post("qwen2.5-vl-7b-instruct", [{"role": "user", "content": [{"type": "input_audio", "input_audio": {}}]}]).status_code == 400


# ---- 8. /v1/completions -----------------------------------------------------------------------------------------

def test_completions_route_meters_and_applies_policy(client, project, clock):
    key = ready(client, project)
    body = {"model": "llama-3.1-8b-instruct", "prompt": "def add(a, b):", "suffix": "return total", "max_tokens": 20,
            "temperature": 0.2, "logprobs": 2}
    r = client.post(f"{BASE}/completions", headers=bearer(key), json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["object"] == "text_completion" and out["choices"][0]["text"].startswith("Mock completion from llama-3.1-8b-instruct")
    assert len(out["choices"][0]["logprobs"]["top_logprobs"][0]) == 2 and out["usage"]["prompt_tokens"] == 6
    rec = gw.get_gateway().token_records[-1]
    assert rec["project_id"] == project["id"] and rec["output_tokens"] == out["usage"]["completion_tokens"]
    r = client.put(f"{BASE}/policies/keys/{key['id']}", params=q(project), headers=ADMIN, json={"approved_models": ["qwen2.5-7b-instruct"]})
    assert r.status_code == 200, r.text
    denied = client.post(f"{BASE}/completions", headers=bearer(key), json=body)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "model_not_approved"
    assert client.post(f"{BASE}/completions", headers=bearer(key), json={**body, "prompt": ["a", "b"]}).status_code == 400
    assert client.post(f"{BASE}/completions", headers=bearer(key), json={**body, "stream": True}).status_code == 400


def test_completions_tenant_isolation(client, project, clock):
    key = new_key(client, project)
    d = dedicated(client, project, "fim")
    name = d["model"]
    other = rival(client)
    mine = client.post(f"{BASE}/completions", headers=bearer(key), json={"model": name, "prompt": "x"})
    theirs = client.post(f"{BASE}/completions", headers=bearer(other["key"]), json={"model": name, "prompt": "x"})
    assert mine.status_code == 200, mine.text
    assert theirs.status_code == 404 and theirs.json()["error"]["code"] == "model_not_found"
    assert not any(r["organisation_id"] == other["org"]["id"] and r["model"] == name for r in gw.get_gateway().token_records)


# ---- 9. InferenceObjective apiVersion ---------------------------------------------------------------------------

def test_inference_objective_uses_the_gie_v1_0_0_group():
    obj = yaml.safe_load(next(m["yaml"] for m in manifests.llmd_objects("x", "ns", "ns-pool", 0) if m["kind"] == "InferenceObjective"))
    assert obj["apiVersion"] == "inference.networking.x-k8s.io/v1alpha2"
    g = facts.load("gateway")["inference_objective"]
    assert "inference.networking.x-k8s.io" in json.dumps(g)


# ---- 10. priority, and everything passed to a real engine ------------------------------------------------------

def test_openai_gateway_passes_every_field_to_the_engine(client, project, clock):
    """GATEWAY_ADAPTER=openai: what reaches vLLM, read off the wire."""
    seen = []

    def handle(req):
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"model": "m", "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": "hi", "reasoning": "because",
            "tool_calls": []}, "logprobs": {"content": [{"token": "hi", "logprob": -0.1, "bytes": [104, 105], "top_logprobs": []}]}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 1, "prompt_tokens_details": {"cached_tokens": 0}}})
    gw._instance = gw.OpenAIGateway(client=rt.RuntimeClient("vllm", "http://vllm", transport=httpx.MockTransport(handle)))
    gw._instance.clock = clock
    key = ready(client, project)
    r = chat(client, key, model=GPT, temperature=0.4, top_p=0.8, seed=3, stop=["END"], logprobs=True, top_logprobs=2,
             reasoning_effort="low", service_tier="priority", structured_outputs={"regex": "[a-z]+"})
    assert r.status_code == 200, r.text
    body = seen[-1]
    assert {k: body[k] for k in ("temperature", "top_p", "seed", "stop", "logprobs", "top_logprobs", "reasoning_effort")} == \
        {"temperature": 0.4, "top_p": 0.8, "seed": 3, "stop": ["END"], "logprobs": True, "top_logprobs": 2, "reasoning_effort": "low"}
    assert body["structured_outputs"] == {"regex": "[a-z]+"} and body["priority"] == -10
    assert body["cache_salt"] == gw._instance.cache_salt(gw._instance.authenticate(key["secret"])["organisation_id"])
    m = r.json()["choices"][0]
    assert m["message"]["reasoning"] == "because" and m["logprobs"]["content"][0]["token"] == "hi"
    chat(client, key, model=GPT, service_tier="background")
    assert seen[-1]["priority"] == 10
    chat(client, key, model=GPT)
    assert "priority" not in seen[-1]                                     # standard is vLLM's default 0
    # images are rebuilt as content parts for the engine
    g = gw._instance
    g.serverless_models[GPT]["vision"] = True
    client.post(f"{BASE}/chat/completions", headers=bearer(key), json={"model": GPT, "messages": _vision()})
    assert seen[-1]["messages"][0]["content"][1] == {"type": "image_url", "image_url": {"url": IMG}}
    client.post(f"{BASE}/completions", headers=bearer(key), json={"model": GPT, "prompt": "def f(", "suffix": ")"})
    assert seen[-1]["prompt"] == "def f(" and seen[-1]["suffix"] == ")" and "messages" not in seen[-1]
