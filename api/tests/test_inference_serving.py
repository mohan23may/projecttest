"""Custom model serving with many LoRA adapters on one base deployment (A1.21) and model routing with fall-back
chains (A1.19), with tenant isolation for both."""
from datetime import datetime, timezone

from app.adapters import metering as mt, serving as sv

from .conftest import ADMIN, DEV, OTHER
from .inference_helpers import BASE, OPERATOR, bearer, chat, clock, dedicated, new_key, org_id, q, rival, signup  # noqa: F401

LLAMA_REPO = "meta-llama/Llama-3.1-8B-Instruct"


def lora_version(client, project, name, base=LLAMA_REPO, kind="lora"):
    m = client.post("/v1/models", params=q(project), json={"name": name, "base_model": base}, headers=DEV).json()
    v = client.post(f"/v1/models/{m['id']}/versions", params=q(project), json={"artifact_uri": f"s3://harbour/{name}/v1", "kind": kind},
                    headers=DEV)
    assert v.status_code == 201, v.text
    return v.json()["id"]


def load(client, project, ep, version_id, name, headers=DEV):
    return client.post(f"{BASE}/adapters", params=q(project), json={"endpoint_id": ep["id"], "model_version_id": version_id,
                                                                   "name": name}, headers=headers)


def external_id(endpoint_id):
    return next(k for k, e in sv.get_serving().endpoints.items() if e["spec"].endpoint_id == endpoint_id)


def test_a1_21_many_adapters_share_one_deployment(client, project, clock):
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    ep = dedicated(client, project)
    key = new_key(client, project)
    adapters = []
    for name in ("triage", "billing", "radiology"):
        r = load(client, project, ep, lora_version(client, project, f"{name}-lora"), name)
        assert r.status_code == 201, r.text
        adapters.append(r.json())
    assert sv.get_serving().loaded_adapters(external_id(ep["id"])).keys() == {"triage", "billing", "radiology"}
    assert len([e for e in sv.get_serving().endpoints.values() if not e["deleted"]]) == 1     # one base deployment
    for i, a in enumerate(adapters):
        assert a["model"] == f"{ep['model']}:{a['name']}"
        for _ in range(i + 1):
            assert chat(client, key, model=a["model"]).status_code == 200
    start, end = datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc)
    lines = mt.get_metering().token_usage(org_id(client), start, end).lines
    out = {l.resource_id: l.quantity for l in lines if l.sku == "dedicated.lora.output_tokens"}
    per_request = out[adapters[0]["id"]]
    assert [out[a["id"]] for a in adapters] == [per_request, 2 * per_request, 3 * per_request]   # metered per adapter
    listed = client.get(f"{BASE}/adapters", params=q(project, endpoint_id=ep["id"]), headers=DEV).json()["items"]
    assert sorted(a["name"] for a in listed) == ["billing", "radiology", "triage"]

    # Unloading one leaves the others serving.
    assert client.delete(f"{BASE}/adapters/{adapters[0]['id']}", params=q(project), headers=DEV).status_code == 204
    assert chat(client, key, model=adapters[0]["model"]).status_code == 404
    assert chat(client, key, model=adapters[1]["model"]).status_code == 200


def test_adapter_checks(client, project, clock):
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    ep = dedicated(client, project)
    r = load(client, project, ep, lora_version(client, project, "qwen-lora", base="Qwen/Qwen2.5-7B-Instruct"), "qw")
    assert r.status_code == 409 and r.json()["error"]["code"] == "base_model_mismatch"
    r = load(client, project, ep, lora_version(client, project, "full-model", kind="full"), "fm")
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_an_adapter"
    vid = lora_version(client, project, "ok-lora")
    assert load(client, project, ep, vid, "ok").status_code == 201
    assert load(client, project, ep, vid, "ok").json()["error"]["code"] == "already_exists"
    # An adapter's licence is gated like any model (A1.6).
    m = client.get("/v1/models", params=q(project, limit=100), headers=DEV).json()["items"]
    mid = next(x["id"] for x in m if x["name"] == "ok-lora")
    client.put(f"{BASE}/models/{mid}/provenance", params=q(project), json={"licence_id": "CC-BY-NC-4.0"}, headers=DEV)
    r = load(client, project, ep, vid, "ok2")
    assert r.status_code == 409 and r.json()["error"]["code"] == "licence_not_approved"


def test_adapter_tenant_isolation(client, project, clock):
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    ep = dedicated(client, project)
    a = load(client, project, ep, lora_version(client, project, "x-lora"), "xa").json()
    r = rival(client)
    assert chat(client, r["key"], model=a["model"]).status_code == 404
    assert client.get(f"{BASE}/adapters", params=q(r["project"]), headers=r["headers"]).json()["items"] == []
    assert client.delete(f"{BASE}/adapters/{a['id']}", params=q(r["project"]), headers=r["headers"]).status_code == 404
    assert client.get(f"{BASE}/adapters", params=q(project), headers=OTHER).status_code == 404
    rival_ep = client.post("/v1/endpoints", params=q(r["project"]), json={"name": "rv", "type": "serverless"}, headers=r["headers"]).json()
    assert load(client, r["project"], rival_ep, a["model_version_id"], "steal", headers=r["headers"]).status_code == 404


ROUTE = {"rules": [{"task": "code", "targets": ["qwen2.5-7b-instruct", "mistral-7b-instruct-v0.3"]},
                   {"task": "cheap", "max_price_per_mtok": 0.25, "targets": ["llama-3.3-70b-instruct", "llama-3.1-8b-instruct"]}],
         "default": ["llama-3.3-70b-instruct"]}


def routed(client, key, task=None, **body):
    headers = {**bearer(key), **({"X-Task": task} if task else {})}
    r = client.post(f"{BASE}/chat/completions", headers=headers,
                    json={"model": "route/assistant", "messages": [{"role": "user", "content": "hi"}], **body})
    return r


def test_a1_19_routing_rules_change_without_client_change(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    r = client.put(f"{BASE}/routes/assistant", params=q(project), json=ROUTE, headers=DEV)
    assert r.status_code == 200 and r.json()["model"] == "route/assistant" and r.json()["revision"] == 1
    out = routed(client, key, metadata={"task": "code"}).json()
    assert out["model"] == "route/assistant" and out["route"]["served_by"] == "qwen2.5-7b-instruct"
    out = routed(client, key, task="cheap").json()           # the 70B model is over the cost ceiling
    assert out["route"]["served_by"] == "llama-3.1-8b-instruct"
    assert out["route"]["attempts"] == [{"model": "llama-3.3-70b-instruct", "skipped": "over_cost_ceiling"}]
    assert routed(client, key).json()["route"]["served_by"] == "llama-3.3-70b-instruct"
    # The operator changes the rule; the client sends exactly the same request.
    client.put(f"{BASE}/routes/assistant", params=q(project), json={**ROUTE, "default": ["gpt-oss-20b"]}, headers=DEV)
    assert routed(client, key).json()["route"]["served_by"] == "gpt-oss-20b"
    assert client.get(f"{BASE}/routes", params=q(project), headers=DEV).json()["items"][0]["revision"] == 2
    models_ = [m["id"] for m in client.get(f"{BASE}/models", headers=bearer(key)).json()["data"]]
    assert "route/assistant" in models_


def test_routing_falls_back_along_the_chain(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    client.put(f"{BASE}/routes/assistant", params=q(project), json=ROUTE, headers=DEV)
    client.put("/v1/internal/inference/pools/shared:qwen2.5-7b-instruct", params={"tokens_per_minute": 0}, headers=OPERATOR)
    out = routed(client, key, task="code").json()
    assert out["route"]["served_by"] == "mistral-7b-instruct-v0.3"
    assert out["route"]["attempts"] == [{"model": "qwen2.5-7b-instruct", "error": "capacity_exceeded"}]
    client.put("/v1/internal/inference/pools/shared:mistral-7b-instruct-v0.3", params={"tokens_per_minute": 0}, headers=OPERATOR)
    r = routed(client, key, task="code")
    assert r.status_code == 503 and r.json()["error"]["code"] == "routes_exhausted" and len(r.json()["error"]["attempts"]) == 2
    # Policy still applies to the target actually served.
    client.put(f"{BASE}/policies/project", params=q(project), json={"approved_models": ["llama-3.1-8b-instruct"]}, headers=ADMIN)
    assert routed(client, key, task="cheap").json()["route"]["served_by"] == "llama-3.1-8b-instruct"


def test_routes_validation_and_isolation(client, project, clock):
    assert client.put(f"{BASE}/routes/Bad_Name", params=q(project), json=ROUTE, headers=DEV).status_code == 422
    assert client.put(f"{BASE}/routes/empty", params=q(project), json={}, headers=DEV).status_code == 422
    client.put(f"{BASE}/routes/assistant", params=q(project), json=ROUTE, headers=DEV)
    r = rival(client)
    assert routed(client, r["key"]).status_code == 404                   # the name is the project's own
    assert client.get(f"{BASE}/routes", params=q(r["project"]), headers=r["headers"]).json()["items"] == []
    assert client.delete(f"{BASE}/routes/assistant", params=q(r["project"]), headers=r["headers"]).status_code == 404
    assert client.get(f"{BASE}/routes", params=q(project), headers=OTHER).status_code == 404
    assert client.delete(f"{BASE}/routes/assistant", params=q(project), headers=DEV).status_code == 204
