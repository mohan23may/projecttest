"""Shared set-up for the bare-metal tests (programme section 9)."""
import pytest

from app.adapters import orchestration as orc
from app.products.baremetal.adapters import inventory as inv

from .conftest import ADMIN
from .test_usage import OPERATOR, Clock, T0, q  # noqa: F401

FROM_TO = {"from": "2026-11-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"}


@pytest.fixture()
def bm(client):
    """A clock shared by orchestration, metering and the bare-metal service; a small mock fleet; Harbour Bank entitled to
    bare metal with a project `metal` (quota 24 GPUs, three nodes) that the ML engineering group can use as developers."""
    from app.adapters import metering as mt
    c = Clock()
    orc.get_orchestration().clock = c
    mt._instance = mt.MockMetering(clock=c)
    inv._instance = inv.MockInventory("H200:4,H100:2")
    harbour = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    assert client.put(f"/v1/internal/organisations/{harbour}/entitlements", json={"services": ["bare_metal", "k8s"]},
                      headers=OPERATOR).status_code == 200
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    p = client.post("/v1/projects", headers=ADMIN, json={
        "name": "metal", "gpu_quota": 24, "services": ["bare_metal"],
        "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"}]})
    assert p.status_code == 201, p.text
    return {"clock": c, "org_id": harbour, "project": p.json()}


def tenant(client, name: str, billing_mode: str = "usage"):
    """Another organisation with bare metal: returns (org id, project, admin headers)."""
    org = client.post("/v1/internal/organisations", json={"name": name, "gpu_quota_total": 256, "billing_mode": billing_mode,
                                                           "admin_email": f"admin@{name.lower()}.test"}, headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": ["bare_metal"]}, headers=OPERATOR)
    who = {"Authorization": f"Bearer dev:admin@{name.lower()}.test"}
    p = client.post("/v1/projects", json={"name": "metal", "gpu_quota": 64, "services": ["bare_metal"]}, headers=who)
    assert p.status_code == 201, p.text
    return org["id"], p.json(), who


def order(client, project, headers, name="box", gpu_type="H200", nodes=1, **extra):
    r = client.post("/v1/bare-metal", params=q(project), json={"name": name, "gpu_type": gpu_type, "nodes": nodes, **extra},
                    headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def hosts(client, **params):
    return client.get("/v1/internal/bare-metal/hosts", params=params, headers=OPERATOR).json()["items"]


def detail(client, project, alloc_id, headers):
    r = client.get(f"/v1/bare-metal/{alloc_id}", params=q(project), headers=headers)
    assert r.status_code == 200, r.text
    return r.json()
