"""Shared set-up for the fleet tests (GPU utilisation, token economics, DCIM)."""
import pytest

from app.adapters import gateway as gw, metering as mt, orchestration as orc, serving as sv, telemetry as tl
from app.products.baremetal.adapters import inventory as inv
from app.products.platform import adapters as pa

from .conftest import ADMIN, DEV
from .platform_util import OPERATOR, T0, Clock, q  # noqa: F401

HOUR = 3600
ALL = ["bare_metal", "k8s", "slurm", "gpu_instances", "jobs", "workspaces", "models", "inference", "serverless"]


@pytest.fixture()
def fleet(client):
    """One clock for every mock system; a small bare-metal fleet; Harbour Bank entitled to everything with a project
    `ops` (all services) where the ML engineering group are developers."""
    c = Clock()
    orc.get_orchestration().clock = c
    mt._instance = mt.MockMetering(clock=c)
    gw.get_gateway().clock = c
    sv.get_serving().clock = c
    pa._clusters = pa.MockClusters(clock=c, op_seconds=30, repair_seconds=300)
    pa._instances = pa.MockInstances(clock=c)
    inv._instance = inv.MockInventory("H200:4,H100:2,B200:1")
    harbour = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    assert client.put(f"/v1/internal/organisations/{harbour}/entitlements", json={"services": ALL},
                      headers=OPERATOR).status_code == 200
    assert client.put(f"/v1/internal/platform/organisations/{harbour}/quotas", json={"quotas": {"H200": 64, "H100": 64}},
                      headers=OPERATOR).status_code == 200
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    p = client.post("/v1/projects", headers=ADMIN, json={
        "name": "ops", "gpu_quota": 32, "services": ALL,
        "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
                   {"principal_type": "group", "principal_id": groups["Applications"], "role": "inference_user",
                    "services": ["inference"]}]})
    assert p.status_code == 201, p.text
    return {"clock": c, "org_id": harbour, "project": p.json(), "telemetry": tl.get_telemetry()}


def bare_metal(client, project, name="train", gpu_type="H200", nodes=1, headers=ADMIN):
    r = client.post("/v1/bare-metal", params=q(project), json={"name": name, "gpu_type": gpu_type, "nodes": nodes}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def cluster(client, project, name="k1", shape="k8s-h200-small", headers=DEV):
    r = client.post("/v1/platform/clusters", params=q(project), json={"name": name, "shape": shape}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def instance(client, project, name="vm1", sku="vm-h100-half", headers=DEV):
    r = client.post("/v1/platform/instances", params=q(project), json={"name": name, "sku_id": sku}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def catalogue_version(client, project, name="llama-3.1-8b-instruct", headers=DEV):
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=headers).json()["items"]
    return next(m for m in items if m["name"] == name)["latest_version"]["id"]


def endpoint(client, project, name="chat", model="llama-3.1-8b-instruct", gpu_type="H200", headers=DEV):
    ep = client.post("/v1/endpoints", params=q(project), json={"name": name, "gpu_type": gpu_type}, headers=headers)
    assert ep.status_code == 201, ep.text
    r = client.post(f"/v1/endpoints/{ep.json()['id']}/deploy", params=q(project),
                    json={"model_version_id": catalogue_version(client, project, model, headers)}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def key(client, project, headers=DEV):
    r = client.post("/v1/api-keys", params=q(project), json={"name": "app"}, headers=headers)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['secret']}"}


def chat(client, k, model, text="How do I reset my password?", **body):
    r = client.post("/v1/inference/chat/completions", headers=k,
                    json={"model": model, "messages": [{"role": "user", "content": text}], **body})
    assert r.status_code == 200, r.text
    return r.json()


def utilisation(client, project, headers=ADMIN, days=7):
    r = client.get("/v1/utilisation", params=q(project, days=days), headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def by_kind(u, kind):
    return [x for x in u["resources"] if x["kind"] == kind]


def rival(client, services=("bare_metal", "inference", "serverless", "models", "k8s", "gpu_instances")):
    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 64, "admin_email": "admin@rival.test"},
                      headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": list(services)}, headers=OPERATOR)
    headers = {"Authorization": "Bearer dev:admin@rival.test"}
    p = client.post("/v1/projects", json={"name": "rival-lab", "gpu_quota": 32, "services": list(services)}, headers=headers)
    assert p.status_code == 201, p.text
    return {"org": org, "project": p.json(), "headers": headers}

