"""Phase 2: endpoints, deploy, API keys, mock serving and gateway, playground (SPEC.md 6, 8, 15.3, 16.3 and 17.2).

Acceptance tests covered here: 1 (new resources), 3 (stage gate, before phase 4's project switch), 7, 8, 13, 20 and 28.
"""
import pytest

from app.adapters import gateway as gw, serving as sv
from app.adapters.gateway import GatewayError

from .conftest import ADMIN, APP, DEV, OTHER

OPERATOR = {"X-Operator-Key": "dev-operator-key"}


def q(project):
    return {"project_id": project["id"]}


def catalogue_version(client, project, headers=DEV, name="llama-3.1-8b-instruct"):
    items = client.get("/v1/models", params={**q(project), "source": "catalogue", "limit": 100}, headers=headers).json()["items"]
    return next(m for m in items if m["name"] == name)["latest_version"]


def new_endpoint(client, project, headers=DEV, **body):
    body = {"name": "chat", "type": "dedicated", "gpu_type": "H200", **body}
    return client.post("/v1/endpoints", params=q(project), json=body, headers=headers)


def deploy(client, project, endpoint_id, version_id, headers=DEV):
    return client.post(f"/v1/endpoints/{endpoint_id}/deploy", params=q(project), json={"model_version_id": version_id}, headers=headers)


def chat(client, project, endpoint_id, headers=DEV):
    return client.post("/v1/playground/chat", params=q(project),
                       json={"endpoint_id": endpoint_id, "messages": [{"role": "user", "content": "Hello there"}]}, headers=headers)


@pytest.fixture()
def live(client, project):
    """A catalogue model deployed to a dedicated endpoint."""
    endpoint = new_endpoint(client, project).json()
    r = deploy(client, project, endpoint["id"], catalogue_version(client, project)["id"])
    assert r.status_code == 200, r.text
    return r.json()


def test_catalogue_model_deploys_and_playground_replies(client, project, live):   # phase 2 "done when"
    assert live["status"] == "ready" and live["url"].endswith("/v1") and live["model"] == "demo-prod/chat"
    assert [(r["model_name"], r["traffic_percent"]) for r in live["routes"]] == [("llama-3.1-8b-instruct", 100)]
    r = chat(client, project, live["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["object"] == "chat.completion" and body["choices"][0]["message"]["content"].startswith("Mock reply")
    assert body["usage"]["total_tokens"] > 0
    assert ("publish_endpoint", live["id"], "demo-prod/chat") in gw.get_gateway().calls


def test_routes_name_the_base_model_a_lora_adapter_must_match(client, project, live):
    # The console picks a LoRA target by this field; endpoint.model is the gateway name, never the base's repo id.
    (route,) = live["routes"]
    assert route["base_model"] == "meta-llama/Llama-3.1-8B-Instruct" != live["model"]


def test_deploying_a_catalogue_model_does_not_change_its_shared_stage(client, project, live):
    assert catalogue_version(client, project)["stage"] == "approved"


def test_version_lineage_lists_this_projects_endpoints(client, project, live):
    vid = live["routes"][0]["model_version_id"]
    detail = client.get(f"/v1/model-versions/{vid}", params=q(project), headers=DEV).json()
    assert detail["lineage"]["endpoints"] == [{"id": live["id"], "name": "chat", "traffic_percent": 100}]
    other = client.post("/v1/projects", json={"name": "research", "services": ["models"]}, headers=ADMIN).json()
    detail = client.get(f"/v1/model-versions/{vid}", params={"project_id": other["id"]}, headers=ADMIN).json()
    assert detail["lineage"]["endpoints"] == []


def test_routing_follows_replicas(client, project):                                 # test 20
    one = new_endpoint(client, project, name="one", max_replicas=1).json()
    many = new_endpoint(client, project, name="many", min_replicas=1, max_replicas=2).json()
    forced = new_endpoint(client, project, name="forced", max_replicas=2, routing="direct").json()
    assert (one["routing"], many["routing"], forced["routing"]) == ("direct", "dynamo", "direct")


def test_candidate_version_cannot_deploy(client, project):                          # test 3
    model = client.post("/v1/models", params=q(project), json={"name": "bot"}, headers=DEV).json()
    v = client.post(f"/v1/models/{model['id']}/versions", params=q(project), json={"artifact_uri": "s3://b/v1"}, headers=DEV).json()
    endpoint = new_endpoint(client, project).json()
    r = deploy(client, project, endpoint["id"], v["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_not_approved"


def test_replace_moves_stages_of_project_versions(client, project):
    from app import models
    from app.db import SessionLocal
    model = client.post("/v1/models", params=q(project), json={"name": "bot"}, headers=DEV).json()
    v1 = client.post(f"/v1/models/{model['id']}/versions", params=q(project), json={"artifact_uri": "s3://b/v1", "kind": "lora"}, headers=DEV).json()
    v2 = client.post(f"/v1/models/{model['id']}/versions", params=q(project), json={"artifact_uri": "s3://b/v2"}, headers=DEV).json()
    with SessionLocal() as db:                       # approval is phase 4; set it directly here
        for vid in (v1["id"], v2["id"]):
            db.get(models.ModelVersion, vid).stage = "approved"
        db.commit()
    endpoint = new_endpoint(client, project).json()
    deploy(client, project, endpoint["id"], v1["id"])
    assert any(c[0] == "load_adapter" for c in sv.get_serving().calls)      # LoRA loaded on the base model
    r = deploy(client, project, endpoint["id"], v2["id"]).json()
    assert [x["version"] for x in r["routes"]] == [2]
    stage = lambda vid: client.get(f"/v1/model-versions/{vid}", params=q(project), headers=DEV).json()["stage"]
    assert (stage(v1["id"]), stage(v2["id"])) == ("approved", "live")
    client.delete(f"/v1/endpoints/{endpoint['id']}", params=q(project), headers=DEV)
    assert stage(v2["id"]) == "approved"


def test_deleting_an_endpoint_unpublishes_it(client, project, live):              # test 7
    key = client.post("/v1/api-keys", params=q(project), json={"name": "app"}, headers=DEV).json()
    gateway = gw.get_gateway()
    assert gateway.handle_customer_request(key["secret"], "demo-prod/chat", [{"role": "user", "content": "hi"}])
    assert client.delete(f"/v1/endpoints/{live['id']}", params=q(project), headers=DEV).status_code == 204
    assert ("unpublish_endpoint", live["id"]) in gateway.calls and "demo-prod/chat" not in gateway.published
    with pytest.raises(GatewayError) as e:
        gateway.handle_customer_request(key["secret"], "demo-prod/chat", [{"role": "user", "content": "hi"}])
    assert e.value.status == 404
    assert client.get(f"/v1/endpoints/{live['id']}", params=q(project), headers=DEV).status_code == 404
    assert client.get("/v1/endpoints", params=q(project), headers=DEV).json()["items"] == []
    assert new_endpoint(client, project).status_code == 201              # the name can be reused


def test_api_key_lives_in_the_gateway_only(client, project):                         # test 28
    r = client.post("/v1/api-keys", params=q(project), json={"name": "backend"}, headers=DEV)
    assert r.status_code == 201
    key = r.json()
    assert key["secret"].startswith("sk-mock-") and key["last_four"] == key["secret"][-4:]
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        row = db.get(models.ApiKey, key["id"])
        stored = {c.name: getattr(row, c.name) for c in models.ApiKey.__table__.columns}
    assert key["secret"] not in str(stored) and "hash" not in stored
    assert "secret" not in client.get("/v1/api-keys", params=q(project), headers=DEV).json()["items"][0]
    assert any(k["project_id"] == project["id"] for k in gw.get_gateway().keys.values())


def test_revoked_key_is_rejected_by_the_gateway(client, project, live):              # test 8
    key = client.post("/v1/api-keys", params=q(project), json={"name": "app"}, headers=DEV).json()
    gateway = gw.get_gateway()
    msg = [{"role": "user", "content": "hi"}]
    assert gateway.handle_customer_request(key["secret"], "demo-prod/chat", msg)["choices"]
    assert client.delete(f"/v1/api-keys/{key['id']}", params=q(project), headers=DEV).status_code == 204
    with pytest.raises(GatewayError) as e:
        gateway.handle_customer_request(key["secret"], "demo-prod/chat", msg)
    assert e.value.status == 401
    listed = client.get("/v1/api-keys", params=q(project), headers=DEV).json()["items"][0]
    assert listed["revoked_at"] is not None


def test_inference_user_can_call_but_not_create(client, project, live):             # test 13
    assert chat(client, project, live["id"], headers=APP).status_code == 200
    assert client.get("/v1/endpoints", params=q(project), headers=APP).status_code == 200
    r = new_endpoint(client, project, headers=APP, name="mine")
    assert r.status_code == 403 and r.json()["error"]["code"] == "role_not_allowed"
    assert deploy(client, project, live["id"], catalogue_version(client, project, headers=DEV)["id"], headers=APP).status_code == 403
    assert client.delete(f"/v1/endpoints/{live['id']}", params=q(project), headers=APP).status_code == 403
    # an inference user may now hold an inference key of their own (scope needs `use`; tests/test_roles_duties.py)
    key = client.post("/v1/api-keys", params=q(project), json={"name": "x"}, headers=APP)
    assert key.status_code == 201 and key.json()["scopes"] == ["inference"]


def test_developers_see_only_their_own_keys(client, project):
    client.post("/v1/api-keys", params=q(project), json={"name": "admin-key"}, headers=ADMIN)
    dev_key = client.post("/v1/api-keys", params=q(project), json={"name": "dev-key"}, headers=DEV).json()
    assert [k["name"] for k in client.get("/v1/api-keys", params=q(project), headers=DEV).json()["items"]] == ["dev-key"]
    assert len(client.get("/v1/api-keys", params=q(project), headers=ADMIN).json()["items"]) == 2
    admin_key = next(k for k in client.get("/v1/api-keys", params=q(project), headers=ADMIN).json()["items"] if k["name"] == "admin-key")
    r = client.delete(f"/v1/api-keys/{admin_key['id']}", params=q(project), headers=DEV)
    assert r.status_code == 403
    assert client.delete(f"/v1/api-keys/{dev_key['id']}", params=q(project), headers=ADMIN).status_code == 204


def test_dedicated_endpoints_need_a_cluster_and_quota(client, project):
    r = new_endpoint(client, project, name="big", max_replicas=3, gpus_per_replica=4)      # 12 GPUs, quota is 8
    assert r.status_code == 403 and r.json()["error"]["code"] == "quota_exceeded"
    assert new_endpoint(client, project, name="ep-a", max_replicas=2, gpus_per_replica=4).status_code == 201
    assert new_endpoint(client, project, name="ep-b").json()["error"]["code"] == "quota_exceeded"
    bare = client.post("/v1/projects", json={"name": "no-cluster", "services": ["inference", "serverless"]}, headers=ADMIN).json()
    r = new_endpoint(client, bare, headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_cluster"
    r = client.post("/v1/endpoints", params=q(bare), json={"name": "shared", "type": "serverless"}, headers=ADMIN)
    assert r.status_code == 201 and r.json()["gpu_type"] is None


def test_serverless_needs_the_serverless_service(client, project):                  # test 15 for endpoints
    r = client.post("/v1/endpoints", params=q(project), json={"name": "shared", "type": "serverless"}, headers=DEV)
    assert r.status_code == 403 and r.json()["error"]["code"] == "service_not_enabled"


def test_playground_needs_a_deployed_endpoint(client, project):
    endpoint = new_endpoint(client, project).json()
    r = chat(client, project, endpoint["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_deployed"


def test_playground_stores_nothing(client, project, live):                          # SPEC.md 13
    from app import models
    from app.db import SessionLocal
    secret_text = "my-private-prompt-7731"
    client.post("/v1/playground/chat", params=q(project),
                json={"endpoint_id": live["id"], "messages": [{"role": "user", "content": secret_text}]}, headers=DEV)
    with SessionLocal() as db:
        for table in models.Base.metadata.sorted_tables:
            for row in db.execute(table.select()).all():
                assert secret_text not in str(row)


def test_changes_are_audited(client, project, live):
    from app import models
    from app.db import SessionLocal
    key = client.post("/v1/api-keys", params=q(project), json={"name": "app"}, headers=DEV).json()
    client.delete(f"/v1/api-keys/{key['id']}", params=q(project), headers=DEV)
    client.delete(f"/v1/endpoints/{live['id']}", params=q(project), headers=DEV)
    with SessionLocal() as db:
        actions = [a.action for a in db.query(models.AuditLog).filter_by(actor="dev@harbourbank.test").order_by(models.AuditLog.at)]
    assert actions == ["endpoint.create", "endpoint.deploy", "api_key.create", "api_key.revoke", "endpoint.delete"]


def test_tenant_isolation(client, project, live):                                    # test 1 for the new resources
    key = client.post("/v1/api-keys", params=q(project), json={"name": "app"}, headers=DEV).json()
    eid = live["id"]

    # Another organisation using the victim's project id.
    assert client.get("/v1/endpoints", params=q(project), headers=OTHER).status_code == 404
    assert client.get(f"/v1/endpoints/{eid}", params=q(project), headers=OTHER).status_code == 404
    assert chat(client, project, eid, headers=OTHER).status_code == 404

    # Another organisation with inference, using its own project and the victim's ids.
    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 4, "admin_email": "admin@rival.test"},
                      headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": ["inference", "serverless", "models"]},
               headers=OPERATOR)
    rival = {"Authorization": "Bearer dev:admin@rival.test"}
    rp = client.post("/v1/projects", json={"name": "rival-lab", "services": ["inference", "serverless", "models"]}, headers=rival).json()
    rq = {"project_id": rp["id"]}
    assert client.get("/v1/endpoints", params=rq, headers=rival).json()["items"] == []
    assert client.get(f"/v1/endpoints/{eid}", params=rq, headers=rival).status_code == 404
    assert client.delete(f"/v1/endpoints/{eid}", params=rq, headers=rival).status_code == 404
    assert chat(client, rp, eid, headers=rival).status_code == 404
    assert client.get("/v1/api-keys", params=rq, headers=rival).json()["items"] == []
    assert client.delete(f"/v1/api-keys/{key['id']}", params=rq, headers=rival).status_code == 404

    # The rival cannot deploy the victim's own model version into its own endpoint.
    model = client.post("/v1/models", params=q(project), json={"name": "bot"}, headers=DEV).json()
    v = client.post(f"/v1/models/{model['id']}/versions", params=q(project), json={"artifact_uri": "s3://b/v1"}, headers=DEV).json()
    rival_ep = client.post("/v1/endpoints", params=rq, json={"name": "rival-ep", "type": "serverless"}, headers=rival).json()
    assert deploy(client, rp, rival_ep["id"], v["id"], headers=rival).status_code == 404

    # A key from the rival's project cannot reach the victim's endpoint through the gateway.
    rival_key = client.post("/v1/api-keys", params=rq, json={"name": "k"}, headers=rival).json()
    with pytest.raises(GatewayError) as e:
        gw.get_gateway().handle_customer_request(rival_key["secret"], "demo-prod/chat", [{"role": "user", "content": "hi"}])
    assert e.value.status == 404


def test_rafay_and_later_adapters_are_stubs():
    with pytest.raises(NotImplementedError):
        sv.NotBuiltServing("blocked").create_endpoint
    with pytest.raises(NotImplementedError):
        gw.NotBuiltGateway("blocked").create_key
