"""A1.20 API breadth and A1.8 serverless sign-up, through the data plane under /v1/inference (programme document
section 14.3; test P9 in miniature: format compatibility, valid structured output, correct tool calls).

Also: replies are deterministic, keys are checked by the gateway, and no prompt or reply is stored (P12, CLAUDE.md 7).
"""
import json

from sqlalchemy import inspect, text

from .conftest import ADMIN, DEV
from .inference_helpers import BASE, bearer, chat, clock, dedicated, new_key, q, signup  # noqa: F401

WEATHER = {"type": "function", "function": {"name": "get_weather", "description": "Weather for a city",
                                            "parameters": {"type": "object", "properties": {
                                                "city": {"type": "string"}, "unit": {"enum": ["celsius", "fahrenheit"]}},
                                                "required": ["city", "unit"]}}}


def test_serverless_needs_sign_up_then_works(client, project, clock):
    """A1.8: the fixture project has no serverless service; sign-up gives the entitlement and the service."""
    key = new_key(client, project)
    r = chat(client, key)
    assert r.status_code == 403 and r.json()["error"]["code"] == "serverless_not_enabled"
    assert client.post(f"{BASE}/serverless/signup", params=q(project), json={"accept_terms": True}, headers=DEV).status_code == 403
    out = signup(client, project)
    assert out["serverless"] and any(m["model"] == "llama-3.1-8b-instruct" for m in out["models"])
    r = chat(client, key)
    assert r.status_code == 200, r.text
    assert "serverless" in client.get(f"/v1/projects/{project['id']}", headers=ADMIN).json()["services"]


def test_published_models_are_public(client):
    items = client.get(f"{BASE}/serverless/models").json()["items"]
    llama = next(i for i in items if i["model"] == "llama-3.1-8b-instruct")
    assert llama["rate_limits"] == {"requests_per_minute": 600, "tokens_per_minute": 200_000}
    p = llama["prices_per_million_tokens"]
    assert p["cached_input"] < p["input"] and p["batch_multiplier"] == 0.5


def test_bad_or_revoked_key_is_refused(client, project, clock):
    assert chat(client, {"secret": "sk-mock-nope"}).status_code == 401
    key = new_key(client, project)
    client.delete(f"/v1/api-keys/{key['id']}", params=q(project), headers=DEV)
    r = chat(client, key)
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_api_key"


def test_chat_completions_shape_and_determinism(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    a, b = chat(client, key).json(), chat(client, key).json()
    assert a["object"] == "chat.completion" and a["choices"][0]["message"]["role"] == "assistant"
    assert a["choices"][0]["message"]["content"] == b["choices"][0]["message"]["content"] == \
        "Mock reply from llama-3.1-8b-instruct (2 words received)."
    assert a["usage"]["prompt_tokens"] == b["usage"]["prompt_tokens"] and a["service_tier"] == "standard"
    assert a["usage"]["total_tokens"] == a["usage"]["prompt_tokens"] + a["usage"]["completion_tokens"]
    short = chat(client, key, max_tokens=2).json()
    assert short["choices"][0]["finish_reason"] == "length" and short["usage"]["completion_tokens"] == 2


def test_dedicated_endpoint_through_data_plane(client, project, clock):
    ep = dedicated(client, project)
    key = new_key(client, project)
    r = chat(client, key, model=ep["model"])
    assert r.status_code == 200 and r.json()["model"] == ep["model"]
    models = [m["id"] for m in client.get(f"{BASE}/models", headers=bearer(key)).json()["data"]]
    assert models == [ep["model"]]          # no serverless models before sign-up


def test_streaming_sse(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    r = chat(client, key, stream=True, stream_options={"include_usage": True})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [l[6:] for l in r.text.split("\n\n") if l.startswith("data: ")]
    assert events[-1] == "[DONE]"
    chunks = [json.loads(e) for e in events[:-1]]
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
    assert text == chat(client, key).json()["choices"][0]["message"]["content"]
    assert chunks[-1]["usage"]["completion_tokens"] > 0 and chunks[-2]["choices"][0]["finish_reason"] == "stop"


def test_structured_output_validated(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    schema = {"type": "object", "properties": {"name": {"type": "string"}, "age": {"type": "integer", "minimum": 18},
                                               "tags": {"type": "array", "items": {"type": "string"}}},
              "required": ["name", "age", "tags"], "additionalProperties": False}
    r = chat(client, key, response_format={"type": "json_schema", "json_schema": {"name": "person", "schema": schema}})
    assert r.status_code == 200, r.text
    assert json.loads(r.json()["choices"][0]["message"]["content"]) == {"name": "mock", "age": 18, "tags": ["mock"]}
    # A schema the reply does not satisfy is caught by the validation, not passed on.
    bad = {"type": "object", "properties": {"code": {"type": "string", "pattern": "^[0-9]+$"}}, "required": ["code"]}
    r = chat(client, key, response_format={"type": "json_schema", "json_schema": {"name": "x", "schema": bad}})
    assert r.status_code == 502 and r.json()["error"]["code"] == "structured_output_invalid"
    r = chat(client, key, response_format={"type": "json_schema", "json_schema": {"name": "x", "schema": {"type": "nope"}}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_json_schema"


def test_tool_calls_parsed_per_model_family(client, project, clock):
    """Llama (llama3_json), Qwen (hermes) and Mistral (mistral) each write tool calls their own way."""
    signup(client, project)
    key = new_key(client, project)
    for model in ("llama-3.1-8b-instruct", "qwen2.5-7b-instruct", "mistral-7b-instruct-v0.3"):
        r = chat(client, key, model=model, text="Weather in Sydney?", tools=[WEATHER])
        choice = r.json()["choices"][0]
        assert choice["finish_reason"] == "tool_calls", (model, choice)
        call = choice["message"]["tool_calls"][0]
        assert call["function"]["name"] == "get_weather"
        assert json.loads(call["function"]["arguments"]) == {"city": "mock", "unit": "celsius"}
    r = chat(client, key, text="Weather in Sydney?", tools=[WEATHER], tool_choice="none").json()
    assert r["choices"][0]["finish_reason"] == "stop" and "tool_calls" not in r["choices"][0]["message"]
    # After the tool result comes back, the model answers in text.
    msgs = [{"role": "user", "content": "Weather?"},
            {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function",
                                                                   "function": {"name": "get_weather", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "22 degrees"}]
    r = client.post(f"{BASE}/chat/completions", headers=bearer(key),
                    json={"model": "qwen2.5-7b-instruct", "messages": msgs, "tools": [WEATHER]}).json()
    assert r["choices"][0]["finish_reason"] == "stop"


def test_parsers_reject_malformed_text():
    from app.products.inference import toolcalls
    assert toolcalls.parse("hermes", "<tool_call>{not json}</tool_call>") == ("<tool_call>{not json}</tool_call>", [])
    assert toolcalls.parse("llama3_json", '{"answer": 1}')[1] == []
    assert toolcalls.parse("mistral", "[TOOL_CALLS] nope")[1] == []
    assert toolcalls.parse("hermes", 'Sure. <tool_call>{"name": "f", "arguments": {"a": 1}}</tool_call>') == \
        ("Sure.", [{"name": "f", "arguments": {"a": 1}}])


def test_responses_format(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    r = client.post(f"{BASE}/responses", headers=bearer(key),
                    json={"model": "gpt-oss-20b", "instructions": "Be brief.", "input": "Hello there", "store": True})
    body = r.json()
    assert r.status_code == 200 and body["object"] == "response" and body["status"] == "completed"
    assert body["output"][0]["content"][0]["type"] == "output_text" and body["store"] is False
    assert body["usage"]["input_tokens"] == body["usage"]["total_tokens"] - body["usage"]["output_tokens"]
    tool = {"type": "function", "name": "lookup", "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}}}
    body = client.post(f"{BASE}/responses", headers=bearer(key),
                       json={"model": "gpt-oss-20b", "input": "Find 7", "tools": [tool], "tool_choice": "required"}).json()
    assert body["output"][0]["type"] == "function_call" and json.loads(body["output"][0]["arguments"]) == {"id": 0}
    fmt = {"format": {"type": "json_schema", "name": "x", "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}}
    body = client.post(f"{BASE}/responses", headers=bearer(key), json={"model": "gpt-oss-20b", "input": "ok?", "text": fmt}).json()
    assert json.loads(body["output"][0]["content"][0]["text"]) == {"ok": True}
    r = client.post(f"{BASE}/responses", headers=bearer(key), json={"model": "gpt-oss-20b", "input": "x", "previous_response_id": "r"})
    assert r.status_code == 400


def test_anthropic_messages_format(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    h = {"x-api-key": key["secret"], "anthropic-version": "2023-06-01"}
    body = {"model": "llama-3.3-70b-instruct", "max_tokens": 64, "system": "You are terse.",
            "messages": [{"role": "user", "content": [{"type": "text", "text": "Hello there"}]}]}
    r = client.post(f"{BASE}/anthropic/v1/messages", headers=h, json=body)
    out = r.json()
    assert r.status_code == 200 and out["type"] == "message" and out["stop_reason"] == "end_turn"
    assert out["content"][0]["type"] == "text" and set(out["usage"]) >= {"input_tokens", "output_tokens", "cache_read_input_tokens"}
    tools = [{"name": "get_weather", "description": "w", "input_schema": WEATHER["function"]["parameters"]}]
    out = client.post(f"{BASE}/anthropic/v1/messages", headers=h,
                      json={**body, "tools": tools, "tool_choice": {"type": "any"}}).json()
    assert out["stop_reason"] == "tool_use" and out["content"][0]["input"] == {"city": "mock", "unit": "celsius"}
    r = client.post(f"{BASE}/anthropic/v1/messages", headers={"x-api-key": "wrong"}, json=body)
    assert r.status_code == 401 and r.json()["type"] == "error" and r.json()["error"]["type"] == "authentication_error"
    r = client.post(f"{BASE}/anthropic/v1/messages", headers=h, json={"model": "x", "messages": []})
    assert r.status_code == 400 and r.json()["error"]["type"] == "invalid_request_error"


def test_embeddings_and_rerank(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    r = client.post(f"{BASE}/embeddings", headers=bearer(key), json={"model": "bge-m3", "input": ["alpha beta", "gamma"]})
    data = r.json()["data"]
    assert r.status_code == 200 and len(data) == 2 and len(data[0]["embedding"]) == 1024
    again = client.post(f"{BASE}/embeddings", headers=bearer(key), json={"model": "bge-m3", "input": "alpha beta", "dimensions": 8}).json()
    assert again["data"][0]["embedding"] == data[0]["embedding"][:8] and again["usage"]["prompt_tokens"] == 2
    r = client.post(f"{BASE}/rerank", headers=bearer(key), json={
        "model": "bge-reranker-v2-m3", "query": "GPU cloud in Sydney", "return_documents": True,
        "documents": ["Bananas are yellow", "A GPU cloud region in Sydney", "Cloud storage"]})
    results = r.json()["results"]
    assert [x["index"] for x in results] == [1, 2, 0] and results[0]["document"]["text"] == "A GPU cloud region in Sydney"
    wrong = chat(client, key, model="bge-m3")
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "model_type_mismatch"


def test_no_prompt_or_reply_is_stored(client, project, clock):
    """CLAUDE.md 7 and P12: after traffic, no table holds the prompt or the reply text."""
    from app.db import engine
    signup(client, project)
    key = new_key(client, project)
    secret_prompt = "zebra-quokka-7731 confidential"
    reply = chat(client, key, text=secret_prompt).json()["choices"][0]["message"]["content"]
    client.post(f"{BASE}/anthropic/v1/messages", headers={"x-api-key": key["secret"]},
                json={"model": "gpt-oss-20b", "max_tokens": 9, "messages": [{"role": "user", "content": secret_prompt}]})
    with engine.connect() as conn:
        for table in inspect(engine).get_table_names():
            for row in conn.execute(text(f'SELECT * FROM "{table}"')):
                blob = " ".join(str(v) for v in row)
                assert "zebra-quokka" not in blob and reply not in blob, table
