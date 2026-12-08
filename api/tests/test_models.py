"""Phase 1: models, versions, registry adapter and catalogue seed (SPEC.md sections 5, 6, 7 and 11)."""
import httpx
import pytest

from app.adapters import registry
from app.adapters.registry import MlflowRegistry, RegistryError
from app.catalogue import CATALOGUE

from .conftest import ADMIN, APP, DEV, OTHER

OPERATOR = {"X-Operator-Key": "dev-operator-key"}


def models_of(client, project_id, headers, **params):
    return client.get("/v1/models", params={"project_id": project_id, **params}, headers=headers)


def new_model(client, project_id, headers=DEV, name="support-bot"):
    return client.post("/v1/models", params={"project_id": project_id},
                       json={"name": name, "base_model": "meta-llama/Llama-3.1-8B-Instruct"}, headers=headers)


def add_version(client, project_id, model_id, headers=DEV, uri="s3://harbour-models/support-bot/v1"):
    return client.post(f"/v1/models/{model_id}/versions", params={"project_id": project_id},
                       json={"artifact_uri": uri, "kind": "lora"}, headers=headers)


def test_catalogue_model_appears_on_models(client, project):          # phase 1 "done when"
    r = models_of(client, project["id"], DEV, source="catalogue")
    assert r.status_code == 200
    items = r.json()["items"]
    assert {m["name"] for m in items} == {c[0] for c in CATALOGUE}
    llama = next(m for m in items if m["name"] == "llama-3.1-8b-instruct")
    assert llama["source"] == "catalogue" and llama["project_id"] is None
    assert llama["latest_version"]["stage"] == "approved" and llama["latest_version"]["version"] == 1


def test_catalogue_is_registered_through_the_adapter(client):
    calls = registry.get_registry().calls
    assert ("create_model", "catalogue.llama-3.1-8b-instruct") in calls
    assert sum(1 for c in calls if c[0] == "set_stage" and c[3] == "approved") == len(CATALOGUE)


def test_catalogue_seed_is_idempotent(client):
    from app.catalogue import seed_catalogue
    from app.db import SessionLocal
    with SessionLocal() as db:
        seed_catalogue(db, registry.get_registry())
    from app import models
    with SessionLocal() as db:
        assert db.query(models.Model).filter_by(source="catalogue").count() == len(CATALOGUE)
        assert db.query(models.ModelVersion).count() == len(CATALOGUE)


def test_create_model_and_register_versions(client, project):
    r = new_model(client, project["id"])
    assert r.status_code == 201, r.text
    model = r.json()
    assert model["source"] == "uploaded" and model["project_id"] == project["id"] and model["latest_version"] is None
    v1 = add_version(client, project["id"], model["id"])
    v2 = add_version(client, project["id"], model["id"], uri="s3://harbour-models/support-bot/v2")
    assert v1.status_code == v2.status_code == 201
    assert (v1.json()["version"], v2.json()["version"]) == (1, 2)
    assert v1.json()["stage"] == "candidate" and v1.json()["kind"] == "lora"

    versions = client.get(f"/v1/models/{model['id']}/versions", params={"project_id": project["id"]}, headers=DEV).json()["items"]
    assert [v["version"] for v in versions] == [2, 1]
    got = client.get(f"/v1/models/{model['id']}", params={"project_id": project["id"]}, headers=DEV).json()
    assert got["latest_version"]["version"] == 2

    detail = client.get(f"/v1/model-versions/{v1.json()['id']}", params={"project_id": project["id"]}, headers=DEV).json()
    assert detail["model"]["name"] == "support-bot"
    assert detail["lineage"] == {"base_model": "meta-llama/Llama-3.1-8B-Instruct", "dataset_id": None, "job_id": None,
                                 "evaluation_id": None, "endpoints": []}

    mlflow_name = f"{project['id']}.support-bot"
    calls = registry.get_registry().calls
    assert ("create_model", mlflow_name) in calls
    assert ("set_stage", mlflow_name, 2, "candidate") in calls


def test_model_changes_are_audited(client, project):
    model = new_model(client, project["id"]).json()
    add_version(client, project["id"], model["id"])
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        actions = [a.action for a in db.query(models.AuditLog).filter_by(actor="dev@harbourbank.test")]
    assert actions == ["model.create", "model_version.register"]


def test_names_are_unique_per_project(client, project):
    assert new_model(client, project["id"]).status_code == 201
    r = new_model(client, project["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_exists"


def test_catalogue_cannot_be_created_or_changed_by_a_tenant(client, project):
    r = client.post("/v1/models", params={"project_id": project["id"]}, json={"name": "x-model", "source": "catalogue"}, headers=ADMIN)
    assert r.status_code == 422
    llama = models_of(client, project["id"], ADMIN, source="catalogue").json()["items"][0]
    assert add_version(client, project["id"], llama["id"], headers=ADMIN).status_code == 409


def test_bad_artifact_uri_is_rejected(client, project):
    model = new_model(client, project["id"]).json()
    assert add_version(client, project["id"], model["id"], uri="file:///etc/passwd").status_code == 422


def test_tenant_isolation(client, project):                            # test 1 for the new resources
    model = new_model(client, project["id"]).json()
    version = add_version(client, project["id"], model["id"]).json()

    # Another organisation, using the victim's project id.
    assert models_of(client, project["id"], OTHER).status_code == 404
    assert client.get(f"/v1/models/{model['id']}", params={"project_id": project["id"]}, headers=OTHER).status_code == 404

    # Another organisation with the models service, using its own project and the victim's ids.
    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 4, "admin_email": "admin@rival.test"},
                      headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": ["models"]}, headers=OPERATOR)
    rival = {"Authorization": "Bearer dev:admin@rival.test"}
    rival_project = client.post("/v1/projects", json={"name": "rival-lab", "services": ["models"]}, headers=rival).json()
    pid = rival_project["id"]
    listed = models_of(client, pid, rival).json()["items"]
    assert listed and all(m["source"] == "catalogue" for m in listed)
    assert client.get(f"/v1/models/{model['id']}", params={"project_id": pid}, headers=rival).status_code == 404
    assert client.get(f"/v1/models/{model['id']}/versions", params={"project_id": pid}, headers=rival).status_code == 404
    assert client.get(f"/v1/model-versions/{version['id']}", params={"project_id": pid}, headers=rival).status_code == 404
    assert add_version(client, pid, model["id"], headers=rival).status_code == 404


def test_project_isolation_inside_one_organisation(client, project):
    model = new_model(client, project["id"]).json()
    other = client.post("/v1/projects", json={"name": "research", "services": ["models"]}, headers=ADMIN).json()
    assert all(m["source"] == "catalogue" for m in models_of(client, other["id"], ADMIN).json()["items"])
    assert client.get(f"/v1/models/{model['id']}", params={"project_id": other["id"]}, headers=ADMIN).status_code == 404
    # The developer has no role in the second project at all.
    assert models_of(client, other["id"], DEV).status_code == 404


def test_roles_and_services_are_checked(client, project):              # 15.4 and test 15
    assert new_model(client, project["id"], headers=APP).status_code in (403, 404)   # inference user: no models access
    client.put(f"/v1/projects/{project['id']}/services", json={"services": ["k8s", "inference"]}, headers=ADMIN)
    r = models_of(client, project["id"], DEV)
    assert r.status_code == 403 and r.json()["error"]["code"] == "service_not_enabled"


def test_viewer_can_read_but_not_create(client, project):
    group = client.post("/v1/groups", json={"name": "Auditors", "member_emails": ["app@harbourbank.test"]}, headers=ADMIN).json()
    client.post(f"/v1/projects/{project['id']}/role-bindings",
                json={"principal_type": "group", "principal_id": group["id"], "role": "viewer"}, headers=ADMIN)
    assert models_of(client, project["id"], APP).status_code == 200
    r = new_model(client, project["id"], headers=APP)
    assert r.status_code == 403 and r.json()["error"]["code"] == "role_not_allowed"


def test_lists_are_paged(client, project):
    first = models_of(client, project["id"], DEV, limit=2).json()
    assert len(first["items"]) == 2 and first["next_cursor"] == "2"
    seen = [m["id"] for m in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        page = models_of(client, project["id"], DEV, limit=2, cursor=cursor).json()
        seen += [m["id"] for m in page["items"]]
        cursor = page["next_cursor"]
    assert len(seen) == len(set(seen)) == len(CATALOGUE)
    assert models_of(client, project["id"], DEV, cursor="abc").status_code == 422


# MLflow adapter against a fake MLflow server.

def fake_mlflow(log):
    versions: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(request.content)
        log.append((request.url.path, body))
        if request.url.path.endswith("registered-models/create"):
            if body["name"] in versions:
                return httpx.Response(400, json={"error_code": "RESOURCE_ALREADY_EXISTS", "message": "exists"})
            versions[body["name"]] = 0
            return httpx.Response(200, json={"registered_model": {"name": body["name"]}})
        if request.url.path.endswith("model-versions/create"):
            if body["name"] not in versions:
                return httpx.Response(404, json={"error_code": "RESOURCE_DOES_NOT_EXIST", "message": "no model"})
            versions[body["name"]] += 1
            return httpx.Response(200, json={"model_version": {"version": str(versions[body["name"]])}})
        if request.url.path.endswith("model-versions/set-tag"):
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"error_code": "ENDPOINT_NOT_FOUND"})

    return httpx.Client(base_url="http://mlflow.test", transport=httpx.MockTransport(handler))


def test_mlflow_adapter_speaks_the_rest_api():
    log: list = []
    reg = MlflowRegistry("http://mlflow.test", client=fake_mlflow(log))
    reg.create_model("p1.bot")
    reg.create_model("p1.bot")                                         # already exists: tolerated
    assert reg.register_version("p1.bot", "s3://b/v1", {"kind": "lora"}) == 1
    assert reg.register_version("p1.bot", "s3://b/v2", {}) == 2
    reg.set_stage("p1.bot", 2, "candidate")
    paths = [p for p, _ in log]
    assert paths.count("/api/2.0/mlflow/registered-models/create") == 2
    assert log[2][1] == {"name": "p1.bot", "source": "s3://b/v1", "tags": [{"key": "kind", "value": "lora"}]}
    assert log[-1][1] == {"name": "p1.bot", "version": "2", "key": "console.stage", "value": "candidate"}
    with pytest.raises(RegistryError):
        reg.register_version("missing", "s3://b/v1", {})


def test_registry_failure_returns_502_and_writes_nothing(client, project):
    class Broken(registry.MockRegistry):
        def create_model(self, name):
            raise RegistryError("MLflow is down")
    from app.main import app
    app.dependency_overrides[registry.get_registry] = Broken
    try:
        r = new_model(client, project["id"])
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 502 and r.json()["error"]["code"] == "registry_unavailable"
    assert all(m["source"] == "catalogue" for m in models_of(client, project["id"], DEV).json()["items"])
