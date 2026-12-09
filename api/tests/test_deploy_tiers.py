"""Deployment tiers and the NVIDIA NIM catalogue (docs/REDESIGN.md sections 3 and 4)."""
from .conftest import ADMIN, OTHER


def q(project):
    return {"project_id": project["id"]}


def test_nim_catalogue_lists_real_images_by_task(client):
    r = client.get("/v1/inference/nim-catalogue", headers=ADMIN).json()
    ids = {i["id"] for i in r["items"]}
    assert {"meta/llama-3.1-8b-instruct", "meta/llama-3.3-70b-instruct", "nvidia/llama-3.1-nemoguard-8b-content-safety"} <= ids
    llama = next(i for i in r["items"] if i["id"] == "meta/llama-3.1-8b-instruct")
    assert llama["image"].startswith("nvcr.io/nim/meta/llama-3.1-8b-instruct:")
    assert {"serverless", "dedicated", "shared", "bare_metal"} == set(llama["tiers"])
    emb = client.get("/v1/inference/nim-catalogue", params={"task": "embedding"}, headers=ADMIN).json()["items"]
    assert emb and all(i["task"] == "embedding" for i in emb) and all("shared" not in i["tiers"] for i in emb)
    assert client.get("/v1/inference/nim-catalogue", params={"q": "reranks"}, headers=ADMIN).json()["items"][0]["task"] == "reranking"


def test_plan_sizes_each_tier(client, project):
    src = {"kind": "nim", "id": "meta/llama-3.3-70b-instruct"}
    load = {"requests_per_minute": 120, "prompt_tokens": 800, "output_tokens": 300}
    plans = {t: client.post("/v1/deployments/plan", params=q(project), json={"source": src, "tier": t, "load": load},
                            headers=ADMIN) for t in ("serverless", "dedicated", "shared", "bare_metal")}
    assert all(r.status_code == 200 for r in plans.values()), {t: r.text for t, r in plans.items()}
    p = {t: r.json() for t, r in plans.items()}
    assert p["serverless"]["gpu_count"] == 0 and float(p["serverless"]["monthly_cost"]) > 0
    assert p["dedicated"]["gpu_type"] == "H200" and p["dedicated"]["tensor_parallel"] >= 1
    kinds = lambda t: [m["kind"] for m in p[t]["manifests"]]
    assert kinds("dedicated") == ["NIMCache", "NIMService"]
    assert "InferencePool" in kinds("shared") and "InferenceObjective" in kinds("shared")
    assert "inference.networking.k8s.io/v1" in next(m["yaml"] for m in p["shared"]["manifests"] if m["kind"] == "InferencePool")
    assert "node-hour" in p["bare_metal"]["price_basis"]
    r = client.post("/v1/deployments/plan", params=q(project), headers=ADMIN,
                    json={"source": {"kind": "nim", "id": "nvidia/llama-nemotron-embed-1b-v2"}, "tier": "shared"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "tier_not_available"


def test_create_dedicated_and_shared_deployments(client, project):
    src = {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}
    r = client.post("/v1/deployments", params=q(project), headers=ADMIN,
                    json={"name": "support-8b", "source": src, "tier": "dedicated", "load": {"requests_per_minute": 30}})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["endpoint_id"] and d["tier"] == "dedicated" and d["plan"]["gpu_type"] == "H200"
    ep = client.get(f"/v1/endpoints/{d['endpoint_id']}", params=q(project), headers=ADMIN).json()
    assert ep["engine"] == "nim" and ep["routes"], ep        # the catalogue version is deployed on it
    r = client.post("/v1/deployments", params=q(project), headers=ADMIN,
                    json={"name": "fleet", "source": src, "tier": "shared", "load": {"requests_per_minute": 30}})
    assert r.status_code == 201, r.text
    assert client.get(f"/v1/endpoints/{r.json()['endpoint_id']}", params=q(project), headers=ADMIN).json()["routing"] == "llm-d"
    assert [x["name"] for x in client.get("/v1/deployments", params=q(project), headers=ADMIN).json()["items"]] == ["fleet", "support-8b"]
    dup = client.post("/v1/deployments", params=q(project), headers=ADMIN, json={"name": "fleet", "source": src, "tier": "dedicated"})
    assert dup.status_code == 409
    assert client.delete(f"/v1/deployments/{d['id']}", params=q(project), headers=ADMIN).status_code == 204
    assert client.get(f"/v1/endpoints/{d['endpoint_id']}", params=q(project), headers=ADMIN).status_code == 404


def test_bare_metal_needs_servers(client, project):
    r = client.post("/v1/deployments", params=q(project), headers=ADMIN,
                    json={"name": "own", "source": {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}, "tier": "bare_metal"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_bare_metal"


def test_hf_source_from_the_library_deploys_its_registry_version(client, project):
    body = {"source": {"kind": "hf", "id": "Qwen/Qwen2.5-7B-Instruct"}, "tier": "dedicated"}
    p = client.post("/v1/deployments/plan", params=q(project), json=body, headers=ADMIN)
    assert p.status_code == 200, p.text
    kinds = [(m["kind"], m["role"]) for m in p.json()["manifests"]]
    assert kinds[:3] == [("Application", "gitops"), ("Values", "gitops"), ("Deployment", "chart")], kinds
    assert "--tensor-parallel-size=1" in p.json()["manifests"][2]["yaml"]
    assert p.json()["serving"]["values"]["model"] == {"servedName": "qwen2-5-7b-instruct", "uri": "Qwen/Qwen2.5-7B-Instruct"}
    # An open model from the library deploys straight away: it serves the library's approved registry version.
    r = client.post("/v1/deployments", params=q(project), json={**body, "name": "qwen"}, headers=ADMIN)
    assert r.status_code == 201, r.text
    ep = client.get(f"/v1/endpoints/{r.json()['endpoint_id']}", params=q(project), headers=ADMIN).json()
    models = client.get("/v1/models", params={**q(project), "source": "catalogue", "limit": 100}, headers=ADMIN).json()["items"]
    qwen = next(m for m in models if m["name"] == "qwen2.5-7b-instruct")["latest_version"]["id"]
    assert [x["model_version_id"] for x in ep["routes"]] == [qwen]
    from app import models as m
    from app.db import SessionLocal
    with SessionLocal() as s:
        created = s.query(m.AuditLog).filter_by(action="deployment.create", target=r.json()["id"]).one()
    assert created.detail["after"]["model_version_id"] == qwen and created.actor == "admin@harbourbank.test"


def test_hf_source_outside_the_library_must_be_registered(client, project):
    body = {"source": {"kind": "hf", "id": "acme-labs/custom-chat-7b"}, "tier": "dedicated", "name": "custom"}
    r = client.post("/v1/deployments", params=q(project), json=body, headers=ADMIN)
    assert r.status_code == 422 and r.json()["error"]["code"] == "register_first"
    assert "not in the model library" in r.json()["error"]["message"]
    # The plan still works: sizing does not need the registry.
    assert client.post("/v1/deployments/plan", params=q(project), json={k: v for k, v in body.items() if k != "name"},
                       headers=ADMIN).status_code == 200


def test_deployments_tenant_isolation(client, project):
    r = client.post("/v1/deployments", params=q(project), headers=ADMIN,
                    json={"name": "iso", "source": {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}, "tier": "dedicated"})
    d = r.json()
    assert client.get("/v1/deployments", params=q(project), headers=OTHER).status_code == 404
    assert client.get(f"/v1/deployments/{d['id']}", params=q(project), headers=OTHER).status_code == 404
    assert client.delete(f"/v1/deployments/{d['id']}", params=q(project), headers=OTHER).status_code == 404
    assert client.post("/v1/deployments/plan", params=q(project), headers=OTHER,
                       json={"source": {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}, "tier": "dedicated"}).status_code == 404


def test_metrics_and_scaling(client, project):
    d = client.post("/v1/deployments", params=q(project), headers=ADMIN,
                    json={"name": "scaled", "source": {"kind": "nim", "id": "meta/llama-3.1-8b-instruct"}, "tier": "dedicated"}).json()
    r = client.patch(f"/v1/deployments/{d['id']}", params=q(project), json={"min_replicas": 0, "max_replicas": 2}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["plan"]["min_replicas"] == 0 and r.json()["plan"]["replicas"] == 2
    assert client.patch(f"/v1/deployments/{d['id']}", params=q(project), json={"min_replicas": 0, "max_replicas": 64},
                        headers=ADMIN).json()["error"]["code"] == "quota_exceeded"
    m = client.get(f"/v1/deployments/{d['id']}/metrics", params=q(project), headers=ADMIN)
    assert m.status_code == 200 and m.json()["totals"]["requests"] == 0
    assert client.get(f"/v1/deployments/{d['id']}/metrics", params=q(project), headers=OTHER).status_code == 404
    assert client.patch(f"/v1/deployments/{d['id']}", params=q(project), json={"min_replicas": 0, "max_replicas": 1},
                        headers=OTHER).status_code == 404
