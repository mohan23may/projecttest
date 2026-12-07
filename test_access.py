"""Acceptance tests 1, 11, 12, 13, 14, 15, 16 and 17 from SPEC.md, for the resources that exist so far."""
from app.adapters import orchestration

from .conftest import ADMIN, APP, DEV, OTHER


def access(client, project, headers):
    r = client.get("/v1/me/access", params={"project_id": project["id"]}, headers=headers)
    return r.status_code, ({s["key"]: s for s in r.json()["services"]} if r.status_code == 200 else r.json())


def test_project_is_created_with_cluster_services_and_grants(client, project):
    assert project["status"] == "active"
    assert project["services"] == ["inference", "k8s", "models"]
    assert project["clusters"][0]["namespace"] == "demo-prod"
    names = [c[0] for c in orchestration.get_orchestration().calls]
    assert names[:2] == ["create_project", "attach_cluster"] and "set_quota" in names and names.count("bind_group") == 2


def test_tenant_isolation(client, project):                      # test 1 and 14
    assert client.get(f"/v1/projects/{project['id']}", headers=OTHER).status_code == 404
    assert client.get("/v1/projects", headers=OTHER).json() == []
    assert access(client, project, OTHER)[0] == 404
    assert client.get(f"/v1/projects/{project['id']}/role-bindings", headers=OTHER).status_code == 404


def test_service_must_be_entitled(client, project):              # test 11
    r = client.post("/v1/projects", json={"name": "p2", "services": ["bare_metal"]}, headers=ADMIN)
    assert r.status_code == 403 and r.json()["error"]["code"] == "service_not_in_plan"


def test_project_quota_cannot_exceed_organisation(client, project):   # test 12
    r = client.post("/v1/projects", json={"name": "p3", "gpu_quota": 25}, headers=ADMIN)
    assert r.status_code == 403 and r.json()["error"]["code"] == "quota_exceeded"
    assert client.post("/v1/projects", json={"name": "p3", "gpu_quota": 24}, headers=ADMIN).status_code == 201
    assert client.get("/v1/organisation", headers=ADMIN).json()["gpu_quota_free"] == 0


def test_roles_give_different_menus(client, project):            # test 13 and phase 0b
    _, dev = access(client, project, DEV)
    _, app_user = access(client, project, APP)
    assert "create" in dev["inference"]["actions"] and "create" in dev["models"]["actions"]
    assert app_user["inference"]["actions"] == ["read", "use"]
    assert app_user["models"]["state"] == "no_access"
    assert dev["bare_metal"]["state"] == "not_in_plan"
    assert dev["slurm"]["state"] == "not_enabled"


def test_only_admins_manage_access(client, project):
    assert client.get(f"/v1/projects/{project['id']}/role-bindings", headers=DEV).status_code == 403
    assert client.post("/v1/projects", json={"name": "p4"}, headers=DEV).status_code == 403


def test_disabling_a_service_hides_it_without_deleting_the_project(client, project):   # test 15
    r = client.put(f"/v1/projects/{project['id']}/services", json={"services": ["k8s", "inference"]}, headers=ADMIN)
    assert r.status_code == 200 and "models" not in r.json()["services"]
    _, dev = access(client, project, DEV)
    assert dev["models"]["state"] == "not_enabled"


def test_create_is_safe_to_retry(client, project):               # test 16
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        p = db.get(models.Project, project["id"])
        p.status = "provisioning"
        db.commit()
    body = {"name": "demo-prod", "environment": "production", "cluster_id": project["clusters"][0]["id"], "gpu_quota": 8,
            "services": ["k8s", "models", "inference"]}
    r = client.post("/v1/projects", json=body, headers=ADMIN)
    assert r.status_code == 201 and r.json()["id"] == project["id"] and len(r.json()["clusters"]) == 1
    assert len(client.get("/v1/projects", headers=ADMIN).json()) == 1


def test_revoking_access_reaches_the_adapter(client, project):   # test 17
    bindings = client.get(f"/v1/projects/{project['id']}/role-bindings", headers=ADMIN).json()
    target = next(b for b in bindings if b["role"] == "inference_user")
    assert client.delete(f"/v1/projects/{project['id']}/role-bindings/{target['id']}", headers=ADMIN).status_code == 204
    assert any(c[0] == "unbind_group" for c in orchestration.get_orchestration().calls)
    assert access(client, project, APP)[0] == 404


def test_operator_onboards_an_organisation(client):              # phase 0a
    key = {"X-Operator-Key": "dev-operator-key"}
    r = client.post("/v1/internal/organisations", json={"name": "New Co", "gpu_quota_total": 4, "admin_email": "a@new.test"}, headers=key)
    assert r.status_code == 201
    r = client.put(f"/v1/internal/organisations/{r.json()['id']}/entitlements", json={"services": ["inference", "serverless", "k8s"]}, headers=key)
    assert len(r.json()["services"]) == 5
    assert client.post("/v1/internal/organisations", json={"name": "X", "gpu_quota_total": 1, "admin_email": "x@x.test"}).status_code == 403
