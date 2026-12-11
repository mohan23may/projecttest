"""One capacity ledger (docs/CAPACITY-LEDGER.md): bare metal in the tenant quota and the regional pools, platform
clusters and instances in the project quota, the contract's in-use figure counting bare metal, training jobs and
dedicated endpoints once, and the org-admin project quota change."""
from sqlalchemy import select

from app import models
from app.adapters.orchestration import get_orchestration
from app.db import SessionLocal
from app.products.platform import models as pm
from app.services.capacity import ProjectLedger

from .bm_helpers import OPERATOR, bm, order, q  # noqa: F401  (fixtures)
from .conftest import ADMIN, DEV, OTHER
from .platform_util import bank_project, clock, make_cluster  # noqa: F401  (fixtures)


def err(r):
    return r.json()["error"]["code"]


def contract(client, headers=ADMIN):
    r = client.get("/v1/platform/contract", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def held(client, region, gpu_type, headers=ADMIN):
    pools = {(x["region"], x["gpu_type"]): x for x in client.get("/v1/platform/capacity", headers=headers).json()["pools"]}
    return pools.get((region, gpu_type), {}).get("held", 0)


def test_ledger_formula_counts_workloads_on_a_cluster_once():
    led = ProjectLedger(cluster=8, workloads=8, direct=0)
    assert led.in_use == 8                                   # the endpoint runs on the cluster's nodes
    assert led.after(8, "workload") == 16                    # beyond the cluster it holds more
    assert led.after(1, "direct") == 9 and led.after(8, "cluster") == 16
    assert ProjectLedger(cluster=0, workloads=4, direct=16).in_use == 20   # attached cluster with no allocation row


def test_bare_metal_holds_the_tenant_quota_and_the_regional_pool(client, bm):
    p = bm["project"]
    a = order(client, p, DEV, name="one", nodes=1)
    assert held(client, "au-syd-1", "H200") == 8                                    # the default region's pool
    with SessionLocal() as db:
        row = db.scalar(select(pm.Allocation).where(pm.Allocation.resource_id == a["id"]))
        assert (row.resource_kind, row.gpus, row.billing_sku, row.ended_at) == ("bare_metal", 8, "node.H200.bare_metal", None)
    c = contract(client)
    mine = next(x for x in c["in_use"]["projects"] if x["project_id"] == p["id"])
    assert mine["direct_gpus"] == 8 and mine["in_use"] == 8 and c["in_use"]["gpus"] >= 8
    # a tenant quota for H200 of 8 is now used up: the next node is refused before any host is touched
    assert client.put(f"/v1/internal/platform/organisations/{bm['org_id']}/quotas", json={"quotas": {"H200": 8}},
                      headers=OPERATOR).status_code == 200
    r = client.post("/v1/bare-metal", params=q(p), json={"name": "two", "gpu_type": "H200", "nodes": 1}, headers=DEV)
    assert r.status_code == 403 and err(r) == "quota_exceeded" and "tenant quota" in r.json()["error"]["message"]
    # releasing ends the allocation, in the pool and the contract
    assert client.delete(f"/v1/bare-metal/{a['id']}", params=q(p), headers=DEV).status_code == 200
    assert held(client, "au-syd-1", "H200") == 0
    assert all(x["project_id"] != p["id"] for x in contract(client)["in_use"]["projects"])


def test_bare_metal_checks_the_region(client, bm):
    p = bm["project"]
    r = client.post("/v1/bare-metal", params=q(p), json={"name": "seoul", "gpu_type": "H200", "nodes": 1, "region": "kr-sel-1"},
                    headers=DEV)
    assert r.status_code == 409 and err(r) == "capacity_unavailable"                # no H200 pool in Seoul
    r = client.post("/v1/bare-metal", params=q(p), json={"name": "nowhere", "gpu_type": "H200", "nodes": 1, "region": "xx-1"},
                    headers=DEV)
    assert r.status_code == 422
    a = order(client, p, DEV, name="melb", nodes=1, region="au-mel-1")
    assert held(client, "au-mel-1", "H200") == 8 and held(client, "au-syd-1", "H200") == 0
    assert a["gpus"] == 8


def test_platform_clusters_and_instances_check_the_project_quota(client, clock):
    p = bank_project(client, quota=8)
    c = make_cluster(client, p)                                                     # 8 H200 GPUs: the whole project quota
    r = client.post("/v1/platform/clusters", params=q(p), json={"name": "c2", "shape": "k8s-h200-small"}, headers=ADMIN)
    assert r.status_code == 403 and err(r) == "quota_exceeded" and "project quota of 8" in r.json()["error"]["message"]
    r = client.post("/v1/platform/instances", params=q(p), json={"name": "vm", "sku_id": "vm-h100-1x"}, headers=ADMIN)
    assert r.status_code == 403 and err(r) == "quota_exceeded"
    clock.t += 3600
    client.get(f"/v1/platform/clusters/{c['id']}", params=q(p), headers=ADMIN)    # ready
    r = client.post(f"/v1/platform/clusters/{c['id']}/scale", params=q(p), json={"nodes": 2}, headers=ADMIN)
    assert r.status_code == 403 and err(r) == "quota_exceeded"


def test_dedicated_endpoints_on_a_cluster_are_not_counted_twice(client, clock):
    p = bank_project(client, quota=8)
    make_cluster(client, p)
    r = client.post("/v1/endpoints", params=q(p), headers=ADMIN,
                    json={"name": "chat", "type": "dedicated", "gpu_type": "H200", "gpus_per_replica": 8})
    assert r.status_code == 201, r.text                                             # runs on the cluster's 8 GPUs
    mine = next(x for x in contract(client)["in_use"]["projects"] if x["project_id"] == p["id"])
    assert (mine["cluster_gpus"], mine["workload_gpus"], mine["direct_gpus"], mine["in_use"]) == (8, 8, 0, 8)
    r = client.post("/v1/endpoints", params=q(p), headers=ADMIN,
                    json={"name": "more", "type": "dedicated", "gpu_type": "H200", "gpus_per_replica": 1})
    assert r.status_code == 403 and err(r) == "quota_exceeded"                      # 9 would not fit the cluster or quota


def test_project_quota_change_is_bounded_and_audited(client, clock):
    p = bank_project(client, quota=8)
    org = client.get("/v1/organisation", headers=ADMIN).json()
    url = f"/v1/projects/{p['id']}/quota"
    assert client.patch(url, json={"gpu_quota": 16}, headers=DEV).status_code == 403          # org admin only
    too_many = org["gpu_quota_free"] + 8 + 1
    r = client.patch(url, json={"gpu_quota": too_many}, headers=ADMIN)
    assert r.status_code == 403 and err(r) == "quota_exceeded"                                  # bounded by unallocated
    make_cluster(client, p)
    r = client.patch(url, json={"gpu_quota": 4}, headers=ADMIN)
    assert r.status_code == 409 and err(r) == "quota_below_use"                                 # the cluster holds 8
    get_orchestration().calls.clear()
    r = client.patch(url, json={"gpu_quota": 16}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["gpu_quota"] == 16 and r.json()["in_use"]["in_use"] == 8
    assert r.json()["gpu_quota_free"] == org["gpu_quota_free"] - 8
    assert [c[0] for c in get_orchestration().calls] == ["set_quota"] and get_orchestration().calls[0][-1] == 16
    with SessionLocal() as db:
        rows = list(db.scalars(select(models.AuditLog).where(models.AuditLog.action == "project.quota",
                                                             models.AuditLog.target == p["id"])))
    assert len(rows) == 1 and rows[0].detail["before"] == {"gpu_quota": 8} and rows[0].detail["after"] == {"gpu_quota": 16}
    assert rows[0].organisation_id == org["id"] and rows[0].actor == "admin@harbourbank.test"


def test_project_quota_change_is_tenant_isolated(client, clock):
    p = bank_project(client, quota=8)
    r = client.patch(f"/v1/projects/{p['id']}/quota", json={"gpu_quota": 0}, headers=OTHER)    # another tenant's admin
    assert r.status_code == 404
    assert client.get(f"/v1/projects/{p['id']}", headers=ADMIN).json()["gpu_quota"] == 8
    # the contract's per-project in-use rows never carry another tenant's projects
    assert all(x["project_id"] != p["id"] for x in contract(client, OTHER)["in_use"]["projects"])
