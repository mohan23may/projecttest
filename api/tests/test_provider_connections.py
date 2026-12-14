"""External inference clouds: the operator connects a provider, a second person approves each customer, customers call
ext/<connection>/<model> through the gateway, and tokens are metered on their own SKUs. Other organisations cannot call
or see another customer's approved models. The real HTTP client is tested against a fake transport."""
import json
from datetime import datetime, timezone

import httpx

from app.adapters import metering as mt, providers as pv

from .conftest import ADMIN
from .inference_helpers import chat, clock, new_key, org_id, rival  # noqa: F401
from .platform_util import OPERATOR

SALES = {**OPERATOR, "X-Operator-Name": "partner.lead"}
APPROVER = {**OPERATOR, "X-Operator-Name": "commercial.director"}
BASE = "/v1/internal/providers"
CONN = {"kind": "fireworks", "slug": "fw", "key_ref": "PROVIDER_KEY_FIREWORKS", "region_note": "United States",
        "models": [{"id": "accounts/example/models/chat-large", "alias": "chat-large"}]}


def _connect(client, body=CONN):
    r = client.post(BASE, json=body, headers=SALES)
    assert r.status_code == 201, r.text
    return r.json()


def _grant(client, conn, org):
    g = client.post(f"{BASE}/{conn['id']}/grants", json={"organisation_id": org}, headers=SALES)
    assert g.status_code == 201, g.text
    return g.json()


def _approved(client, project):
    conn = _connect(client)
    g = _grant(client, conn, org_id(client))
    assert client.post(f"{BASE}/grants/{g['id']}/approve", headers=APPROVER).status_code == 200
    return conn, g


def test_operator_routes_need_the_operator_key(client):
    assert client.get(BASE).status_code in (401, 403)
    assert client.get(BASE, headers=ADMIN).status_code in (401, 403)
    assert client.post(BASE, json=CONN, headers=ADMIN).status_code in (401, 403)


def test_connection_validation_and_no_secret(client):
    bad = [{**CONN, "kind": "other"}, {**CONN, "key_ref": "DATABASE_URL"}, {**CONN, "key_ref": "sk-live-123"},
           {**CONN, "base_url": "https://example.test/v1"},
           {**CONN, "kind": "openai_compatible"}, {**CONN, "kind": "openai_compatible", "base_url": "http://10.0.0.5/v1"},
           {**CONN, "kind": "openai_compatible", "base_url": "https://user:pw@host.test/v1"},
           {**CONN, "slug": "Bad Slug"}, {**CONN, "models": []},
           {**CONN, "models": [{"id": "a", "alias": "x"}, {"id": "b", "alias": "x"}]}]
    for body in bad:
        assert client.post(BASE, json=body, headers=SALES).status_code == 422, body
    c = _connect(client)
    assert c["effective_base_url"] == "https://api.fireworks.ai/inference/v1" and c["key_present"] is False
    assert c["callable_models"] == ["ext/fw/chat-large"]
    assert client.post(BASE, json=CONN, headers=SALES).status_code == 409
    vpc = _connect(client, {**CONN, "kind": "openai_compatible", "slug": "vpc", "base_url": "https://llm.customer-vpc.test/v1"})
    assert vpc["effective_base_url"] == "https://llm.customer-vpc.test/v1"


def test_second_person_approves_then_customer_calls(client, project, clock):
    conn = _connect(client)
    key = new_key(client, project)
    before = chat(client, key, model="ext/fw/chat-large")
    assert before.status_code == 403 and before.json()["error"]["code"] == "provider_not_approved"
    g = _grant(client, conn, org_id(client))
    assert client.post(f"{BASE}/{conn['id']}/grants", json={"organisation_id": org_id(client)}, headers=SALES).status_code == 409
    same = client.post(f"{BASE}/grants/{g['id']}/approve", headers=SALES)
    assert same.status_code == 409 and "same_person" in same.text
    assert chat(client, key, model="ext/fw/chat-large").status_code == 403       # pending is not approved
    ok = client.post(f"{BASE}/grants/{g['id']}/approve", headers=APPROVER).json()
    assert ok["status"] == "approved" and ok["approved_by"] == "dev-operator:commercial.director"

    r = chat(client, key, model="ext/fw/chat-large", text="Summarise the fee schedule")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "ext/fw/chat-large" and body["choices"][0]["message"]["content"].startswith("Reply from Fireworks AI")
    assert body["usage"]["completion_tokens"] > 0 and body["service_tier"] == "standard"
    listed = client.get("/v1/inference/models", headers={"Authorization": f"Bearer {key['secret']}"}).json()["data"]
    assert {"id": "ext/fw/chat-large", "object": "model", "owned_by": "Fireworks AI", "type": "external"} in listed
    mine = client.get("/v1/providers/models", params={"project_id": project["id"]}, headers=ADMIN).json()
    assert mine["items"][0]["model"] == "ext/fw/chat-large" and "leave the operator's GPUs" in mine["notice"]

    # Anthropic Messages format reaches the same provider
    m = client.post("/v1/inference/anthropic/v1/messages", headers={"x-api-key": key["secret"]},
                    json={"model": "ext/fw/chat-large", "max_tokens": 64, "messages": [{"role": "user", "content": "Hi"}]})
    assert m.status_code == 200 and m.json()["content"][0]["text"].startswith("Reply from")

    # metered on its own SKU, token counts only
    rep = mt.get_metering().token_usage(org_id(client), datetime(2026, 12, 1, tzinfo=timezone.utc),
                                        datetime(2027, 1, 1, tzinfo=timezone.utc))
    ext = [ln for ln in rep.lines if ln.service_key == "external_inference"]
    assert {ln.sku for ln in ext} >= {"external.fireworks.input_tokens", "external.fireworks.output_tokens"}
    assert all(set(r) >= {"input_tokens", "output_tokens"} and "messages" not in r and "text" not in r
               for r in pv.recorder.records)


def test_refusals(client, project, clock):
    conn, g = _approved(client, project)
    key = new_key(client, project)
    assert chat(client, key, model="ext/fw/missing").json()["error"]["code"] == "model_not_found"
    assert chat(client, key, model="ext/fw/chat-large", service_tier="priority").status_code == 400
    assert chat(client, key, model="ext/fw/chat-large", n=2).status_code == 400
    emb = client.post("/v1/inference/embeddings", headers={"Authorization": f"Bearer {key['secret']}"},
                      json={"model": "ext/fw/chat-large", "input": "x"})
    assert emb.status_code == 400
    assert client.patch(f"{BASE}/{conn['id']}", json={"enabled": False}, headers=SALES).status_code == 200
    assert chat(client, key, model="ext/fw/chat-large").status_code == 503
    client.patch(f"{BASE}/{conn['id']}", json={"enabled": True}, headers=SALES)
    assert chat(client, key, model="ext/fw/chat-large").status_code == 200
    assert client.post(f"{BASE}/grants/{g['id']}/revoke", headers=APPROVER).json()["status"] == "revoked"
    assert chat(client, key, model="ext/fw/chat-large").json()["error"]["code"] == "provider_not_approved"


def test_tenant_isolation(client, project, clock):
    _approved(client, project)
    other = rival(client)
    r = chat(client, other["key"], model="ext/fw/chat-large")
    assert r.status_code == 403 and r.json()["error"]["code"] == "provider_not_approved"
    assert client.get("/v1/providers/models", params={"project_id": other["project"]["id"]},
                      headers=other["headers"]).json()["items"] == []
    assert client.get("/v1/providers/models", params={"project_id": project["id"]},
                      headers=other["headers"]).status_code in (403, 404)
    names = [m["id"] for m in client.get("/v1/inference/models", headers={"Authorization": f"Bearer {other['key']['secret']}"}).json()["data"]]
    assert "ext/fw/chat-large" not in names
    rep = mt.get_metering().token_usage(other["org"]["id"], datetime(2026, 12, 1, tzinfo=timezone.utc),
                                        datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert not [ln for ln in rep.lines if ln.service_key == "external_inference"]


def test_http_client_against_a_fake_provider(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "accounts/example/models/chat-large"}]})
        if request.headers["authorization"] == "Bearer wrong":
            return httpx.Response(401, json={"error": "nope"})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\": \"fees\"}"}}]},
            "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 40, "completion_tokens": 9,
                                                       "prompt_tokens_details": {"cached_tokens": 16}}})

    conn = {"id": "c", "kind": "together", "base_url": None, "key_ref": "PROVIDER_KEY_TOGETHER", "enabled": True,
            "models": [{"id": "accounts/example/models/chat-large", "alias": "x"}]}
    client = pv.HttpProviders(transport=httpx.MockTransport(handler))
    monkeypatch.delenv("PROVIDER_KEY_TOGETHER", raising=False)
    try:
        client.chat(conn, "m", {"model": "m", "messages": []})
        raise AssertionError("expected provider_key_missing")
    except pv.ProviderError as e:
        assert e.code == "provider_key_missing"
    monkeypatch.setenv("PROVIDER_KEY_TOGETHER", "test-token")
    from app.adapters.gateway_dataplane import InferenceRequest
    req = InferenceRequest(model="ext/t/x", messages=[{"role": "user", "content": "fees?"}], max_tokens=50,
                           tools=[{"name": "lookup", "description": "", "parameters": {"type": "object"}}],
                           sampling={"temperature": 0.2, "top_k": 5, "n": 1})
    body = pv.request_body("accounts/example/models/chat-large", req)
    reply = pv.parse_reply(client.chat(conn, body["model"], body))
    sent = seen[-1]
    assert str(sent.url) == "https://api.together.xyz/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer test-token"
    payload = json.loads(sent.content)
    assert payload["temperature"] == 0.2 and "top_k" not in payload and "n" not in payload
    assert payload["tools"][0]["function"]["name"] == "lookup"
    assert reply["tool_calls"] == [{"name": "lookup", "arguments": {"q": "fees"}}]
    assert (reply["input_tokens"], reply["cache_read_input_tokens"], reply["output_tokens"]) == (24, 16, 9)
    assert client.check(conn)["models_listed"] == ["accounts/example/models/chat-large"]
    monkeypatch.setenv("PROVIDER_KEY_TOGETHER", "wrong")
    try:
        client.chat(conn, "m", {"model": "m", "messages": []})
        raise AssertionError("expected provider_auth_failed")
    except pv.ProviderError as e:
        assert e.code == "provider_auth_failed" and "nope" not in e.message
