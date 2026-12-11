"""Roles (ARCHITECTURE-EVIDENCE.md 2(e)): model approval needs `manage` and an approver who is not the author;
inference users can create inference keys; service-account principals are refused; the rate card follows the role."""
from sqlalchemy import select

from app import models
from app.db import SessionLocal

from .conftest import ADMIN, APP, DEV, OTHER
from .test_lifecycle import bot  # noqa: F401  (fixture)
from .test_usage import q


def err(r):
    return r.json()["error"]["code"]


def no_gate(client, project):
    assert client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN).status_code == 200


def test_approval_needs_manage(client, project, bot):
    no_gate(client, project)
    v = bot["v1"]["id"]
    r = client.post(f"/v1/model-versions/{v}/approve", params=q(project), headers=DEV)          # developer: create only
    assert r.status_code == 403 and err(r) == "role_not_allowed"
    r = client.post(f"/v1/model-versions/{v}/reject", params=q(project), headers=DEV)
    assert r.status_code == 403 and err(r) == "role_not_allowed"
    r = client.post(f"/v1/model-versions/{v}/approve", params=q(project), headers=ADMIN)       # org admin, not the author
    assert r.status_code == 200 and r.json()["stage"] == "approved", r.text
    assert client.post(f"/v1/model-versions/{bot['v2']['id']}/archive", params=q(project), headers=DEV).status_code == 200


def test_the_author_cannot_approve_their_own_version(client, project):
    no_gate(client, project)
    model = client.post("/v1/models", params=q(project), json={"name": "mine", "base_model": "meta-llama/Llama-3.1-8B-Instruct"},
                        headers=ADMIN).json()
    v = client.post(f"/v1/models/{model['id']}/versions", params=q(project), json={"artifact_uri": "s3://b/m1"},
                    headers=ADMIN).json()
    r = client.post(f"/v1/model-versions/{v['id']}/approve", params=q(project), headers=ADMIN)
    assert r.status_code == 403 and err(r) == "separation_of_duties"
    with SessionLocal() as db:
        assert db.get(models.ModelVersion, v["id"]).stage != "approved"
    assert client.post(f"/v1/model-versions/{v['id']}/reject", params=q(project), headers=ADMIN).status_code == 200


def test_inference_users_create_inference_keys_only(client, project):
    r = client.post("/v1/api-keys", params=q(project), json={"name": "app-key", "scopes": ["inference"]}, headers=APP)
    assert r.status_code == 201, r.text
    assert r.json()["scopes"] == ["inference"] and r.json()["created_by"] == "app@harbourbank.test"
    r = client.post("/v1/api-keys", params=q(project), json={"name": "admin-key", "scopes": ["manage"]}, headers=APP)
    assert r.status_code == 422                                                                 # no such scope
    mine = client.get("/v1/api-keys", params=q(project), headers=APP).json()["items"]
    assert [k["name"] for k in mine] == ["app-key"]


def test_viewers_cannot_create_keys(client):
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    p = client.post("/v1/projects", headers=ADMIN, json={"name": "look", "gpu_quota": 0, "services": ["inference"], "grants": [
        {"principal_type": "group", "principal_id": groups["Applications"], "role": "viewer"}]}).json()
    r = client.post("/v1/api-keys", params=q(p), json={"name": "k", "scopes": ["inference"]}, headers=APP)
    assert r.status_code == 403 and err(r) == "role_not_allowed"
    assert client.post("/v1/api-keys", params=q(p), json={"name": "k", "scopes": ["inference"]}, headers=OTHER).status_code == 404


def test_service_account_principals_are_refused(client):
    r = client.post("/v1/projects", headers=ADMIN, json={"name": "sa", "gpu_quota": 0, "services": ["inference"], "grants": [
        {"principal_type": "service_account", "principal_id": "ci-bot", "role": "inference_user"}]})
    assert r.status_code == 422                                                                 # no service-account model yet
    with SessionLocal() as db:
        assert db.scalar(select(models.RoleBinding).where(models.RoleBinding.principal_type == "service_account")) is None


def test_prices_follow_the_role(client, project):
    assert client.get("/v1/prices", headers=ADMIN).status_code == 200
    assert client.get("/v1/prices", headers=DEV).status_code == 200                            # can create resources
    r = client.get("/v1/prices", headers=APP)                                                   # inference user only
    assert r.status_code == 403 and err(r) == "role_not_allowed"
