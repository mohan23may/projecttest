"""Helpers for the platform tests (app/products/platform)."""
from datetime import datetime, timezone

import pytest

from app.adapters import gateway as gw, metering as mt, serving as sv
from app.products.platform import adapters as pa

from .conftest import ADMIN, as_user

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
T0 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture()
def clock(client):
    """One mock clock for the platform mocks, serving, gateway and metering."""
    c = Clock()
    pa._clusters = pa.MockClusters(clock=c, op_seconds=30, repair_seconds=300)
    pa._instances = pa.MockInstances(clock=c)
    pa._enclaves = pa.MockEnclaves(clock=c)
    sv.get_serving().clock = c
    gw.get_gateway().clock = c
    mt._instance = mt.MockMetering(clock=c)
    return c


def q(project, **extra):
    return {"project_id": project["id"] if isinstance(project, dict) else project, **extra}


def order(client, name="Northwind Labs", ref=None, skus=("k8s-h200-node",), services=("inference", "models"),
          quota=32, sovereign=False, billing_mode="usage"):
    """Place an order for a new tenant (E1) and return (order, admin headers)."""
    slug = name.split()[0].lower()
    body = {"order_ref": ref or f"ord-{slug}", "customer_name": name, "admin_email": f"admin@{slug}.test",
            "billing_mode": billing_mode, "gpu_quota_total": quota, "skus": list(skus), "services": list(services),
            "sovereign": sovereign}
    r = client.post("/v1/internal/platform/orders", json=body, headers=OPERATOR)
    assert r.status_code == 201, r.text
    return r.json(), as_user(f"admin@{slug}.test")


def new_project(client, headers, name="platform", services=("k8s", "gpu_instances"), quota=8, grants=()):
    r = client.post("/v1/projects", json={"name": name, "gpu_quota": quota, "services": list(services), "grants": list(grants)},
                    headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def bank_project(client, services=("k8s", "gpu_instances", "inference", "models"), name="plat", quota=24):
    """A Harbour Bank project where the ML engineering group (dev@harbourbank.test) are developers."""
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    grant = {"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"}
    return new_project(client, ADMIN, name, services, quota, [grant])


def make_cluster(client, project, headers=ADMIN, name="c1", shape="k8s-h200-small", **extra):
    r = client.post("/v1/platform/clusters", params=q(project), json={"name": name, "shape": shape, **extra}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def get_cluster(client, project, cluster, headers=ADMIN):
    r = client.get(f"/v1/platform/clusters/{cluster['id']}", params=q(project), headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def err(r):
    return r.json()["error"]["code"]
