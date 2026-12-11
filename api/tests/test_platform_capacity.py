"""C.3 quotas and reservations, C.4 and C.8 self-service GPU instances (on-demand, reserved, preemptible; container,
VM and fractional SKUs) metered through the mock metering system, and C.9 sovereign placement with assurance
evidence. E3 tenant isolation for instances, reservations, capacity and evidence."""
import pytest

from app import config
from app.products.platform import adapters as pa

from .conftest import ADMIN, DEV, OTHER
from .platform_util import OPERATOR, bank_project, clock, err, make_cluster, new_project, order, q  # noqa: F401


def launch(client, project, sku, headers=DEV, name="i1", region=None):
    body = {"name": name, "sku_id": sku, **({"region": region} if region else {})}
    return client.post("/v1/platform/instances", params=q(project), json=body, headers=headers)


def reserve(client, headers, gpus, region="au-mel-1", gpu_type="H200", months=3):
    return client.post("/v1/platform/reservations", json={"region": region, "gpu_type": gpu_type, "gpus": gpus, "months": months},
                       headers=headers)


def collected_usage(client, project, headers=DEV):
    r = client.post("/v1/internal/usage/collect", json={"from": "2026-12-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"}, headers=OPERATOR)
    assert r.status_code == 200
    return client.get("/v1/usage", params=q(project, **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}),
                      headers=headers).json()


def test_launch_release_and_metering(client, clock):                                                 # C.4, C.8
    p = bank_project(client)
    vm = launch(client, p, "vm-h100-half", name="vm1")
    assert vm.status_code == 201, vm.text
    assert (vm.json()["kind"], vm.json()["gpus"], vm.json()["status"]) == ("vm", 0.5, "running")
    assert next(iter(pa.get_instances().instances)).startswith("kubevirt-vm-")
    pre = launch(client, p, "inst-h100-1x-preemptible", name="pre1").json()
    clock.t += 3600
    assert client.delete(f"/v1/platform/instances/{vm.json()['id']}", params=q(p), headers=DEV).json()["status"] == "released"
    clock.t += 3600
    rep = collected_usage(client, p)
    lines = {l["resource_id"]: l for l in rep["lines"] if l["service_key"] == "gpu_instances"}
    assert (lines[vm.json()["id"]]["quantity"], lines[vm.json()["id"]]["sku"]) == (1800, "gpu.H100.vm_fractional")   # half a GPU, one hour
    assert lines[vm.json()["id"]]["amount"] == pytest.approx(0.5 * 2.75)
    assert (lines[pre["id"]]["quantity"], lines[pre["id"]]["amount"]) == (7200, pytest.approx(2 * 1.30))           # preemptible rate
    items = client.get("/v1/platform/instances", params=q(p), headers=DEV).json()["items"]
    assert {i["name"]: i["status"] for i in items} == {"vm1": "released", "pre1": "running"}


def test_instance_validation(client, clock):
    p = bank_project(client)
    assert err(launch(client, p, "mkt-vector-db")) == "invalid_request"
    assert err(launch(client, p, "inst-h200-1x", region="kr-sel-1")) == "not_offered_in_region"
    assert err(launch(client, p, "inst-h200-1x-reserved")) == "no_reservation"                    # reserved SKUs need a reservation
    no_service = client.post("/v1/projects", json={"name": "plain", "services": ["k8s"]}, headers=ADMIN).json()
    assert err(launch(client, no_service, "inst-h200-1x", headers=ADMIN)) == "service_not_enabled"


def test_reservation_holds_capacity(client, clock):                                                   # C.3
    r = reserve(client, ADMIN, 24)
    assert r.status_code == 201, r.text
    assert (r.json()["status"], r.json()["months"]) == ("active", 3)
    big, big_admin = order(client, "Bigcorp AI", skus=("inst-h200-1x", "k8s-h200-node"), quota=64)
    assert reserve(client, big_admin, 8).status_code == 201                                       # the pool of 32 is now held
    assert err(reserve(client, big_admin, 1)) == "capacity_unavailable"                           # others refused when full
    bp = new_project(client, big_admin, "bigp", ("gpu_instances", "k8s"), quota=16)
    # each tenant can still use what it reserved, though the pool is full ...
    make_cluster(client, bp, big_admin, name="mine", region="au-mel-1")                           # 8 GPUs inside Bigcorp's 8
    # ... but nothing beyond it
    assert err(launch(client, bp, "inst-h200-1x", headers=big_admin, name="extra", region="au-mel-1")) == "capacity_unavailable"
    p = bank_project(client)
    assert launch(client, p, "inst-h200-1x-reserved", region="au-mel-1").status_code == 201
    assert make_cluster(client, p, name="inres", region="au-mel-1")["gpus"] == 8                # 9 of Harbour Bank's 24
    assert launch(client, bp, "inst-h200-1x", headers=big_admin, name="syd").status_code == 201  # other regions are open
    assert reserve(client, ADMIN, 1, months=13).status_code == 422                                # 1 to 12 months
    assert reserve(client, ADMIN, 1, months=0).status_code == 422
    held = {(x["region"], x["gpu_type"]): x for x in client.get("/v1/platform/capacity", headers=ADMIN).json()["pools"]}
    assert (held[("au-mel-1", "H200")]["reserved"], held[("au-mel-1", "H200")]["in_use"]) == (24, 9)


def test_over_quota_refused(client, clock):                                                           # C.3
    assert client.put(f"/v1/internal/platform/organisations/{client.get('/v1/organisation', headers=ADMIN).json()['id']}/quotas",
                      json={"quotas": {"H200": 8}}, headers=OPERATOR).status_code == 200
    assert err(reserve(client, ADMIN, 16, region="au-syd-1")) == "quota_exceeded"
    p = bank_project(client)
    make_cluster(client, p)                                                                       # 8 H200 GPUs: the whole quota
    assert err(launch(client, p, "inst-h200-1x")) == "quota_exceeded"
    assert launch(client, p, "vm-h100-1x").status_code == 201                                     # H100 falls back to the org total
    cap = client.get("/v1/platform/capacity", headers=ADMIN).json()
    assert cap["quotas_by_gpu_type"] == {"H200": 8} and cap["held_total"] == 9


def test_preemptible_instances_yield_to_others(client, clock):                                        # C.8
    p = bank_project(client)
    pre = launch(client, p, "inst-h100-1x-preemptible", region="kr-sel-1").json()
    big, big_admin = order(client, "Bigcorp AI", skus=("k8s-h100-node",), quota=64)
    bp = new_project(client, big_admin, "bigp", ("k8s",), quota=16)
    r = client.post("/v1/platform/clusters", params=q(bp), json={"name": "seoul", "shape": "k8s-h100-small", "nodes": 2,
                                                                 "region": "kr-sel-1"}, headers=big_admin)
    assert r.status_code == 201, r.text                                                           # 16 GPUs: the whole Seoul pool
    got = client.get(f"/v1/platform/instances/{pre['id']}", params=q(p), headers=DEV).json()
    assert got["status"] == "preempted" and got["released_at"]
    assert err(launch(client, p, "inst-h100-1x-preemptible", name="again", region="kr-sel-1")) == "capacity_unavailable"
    assert err(launch(client, p, "vm-h100-1x", name="od", region="kr-sel-1")) == "capacity_unavailable"


def test_sovereign_tenant_is_pinned_to_australia(client, clock):                                       # C.9
    o, who = order(client, "Gov Health", skus=("k8s-h100-node", "vm-h100-1x"), quota=32, sovereign=True)
    assert o["detail"]["sovereign"] is True
    p = new_project(client, who, "secure", ("k8s", "gpu_instances"))
    r = client.post("/v1/platform/clusters", params=q(p), json={"name": "kr", "shape": "k8s-h100-small", "region": "kr-sel-1"}, headers=who)
    assert r.status_code == 403 and err(r) == "sovereignty_violation"
    assert err(launch(client, p, "vm-h100-1x", headers=who, region="kr-sel-1")) == "sovereignty_violation"
    c = make_cluster(client, p, who, name="mel", shape="k8s-h100-small", region="au-mel-1")
    assert (c["region"], c["control_plane_region"]) == ("au-mel-1", "au-syd-1")                 # control plane pinned
    assert pa.get_clusters().clusters[f"rafay-cl-{c['id'][:8]}"]["control_plane_region"] == "au-syd-1"
    ev = client.post("/v1/platform/sovereignty/evidence", headers=who)
    assert ev.status_code == 201
    detail = ev.json()["detail"]
    assert ev.json()["status"] == "compliant" and detail["policy"]["country"] == "AU"
    assert [(x["id"], x["countries"], x["compliant"]) for x in detail["resources"]] == [(c["id"], ["AU"], True)]
    assert len(client.get("/v1/platform/sovereignty/evidence", headers=who).json()["items"]) == 1
    assert client.get("/v1/platform/sovereignty", headers=who).json()["items"][0]["scope"] == "organisation"


def test_sovereign_project(client, clock):                                                             # C.9
    p = bank_project(client, quota=16)
    other = bank_project(client, name="open", quota=8)
    r = client.put(f"/v1/platform/projects/{p['id']}/sovereignty", json={"sovereign": True}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["scope"] == "project"
    assert client.put(f"/v1/platform/projects/{p['id']}/sovereignty", json={"sovereign": True}, headers=DEV).status_code == 403
    assert err(client.put(f"/v1/platform/projects/{p['id']}/sovereignty", json={"control_plane_region": "kr-sel-1"},
                          headers=ADMIN)) == "sovereignty_violation"
    assert err(launch(client, p, "vm-h100-1x", region="kr-sel-1")) == "sovereignty_violation"
    assert launch(client, other, "vm-h100-1x", region="kr-sel-1").status_code == 201             # other projects are free


def test_tenant_isolation(client, clock):                                                              # E3
    p = bank_project(client)
    i = launch(client, p, "vm-h100-1x").json()
    reserve(client, ADMIN, 4)
    client.put(f"/v1/platform/projects/{p['id']}/sovereignty", json={"sovereign": True}, headers=ADMIN)
    client.post("/v1/platform/sovereignty/evidence", headers=ADMIN)
    assert client.get("/v1/platform/instances", params=q(p), headers=OTHER).status_code == 404
    assert client.get(f"/v1/platform/instances/{i['id']}", params=q(p), headers=OTHER).status_code == 404
    assert client.delete(f"/v1/platform/instances/{i['id']}", params=q(p), headers=OTHER).status_code == 404
    assert client.get("/v1/platform/reservations", headers=OTHER).json()["items"] == []
    assert client.get("/v1/platform/capacity", headers=OTHER).json()["pools"] == []
    assert client.get("/v1/platform/sovereignty", headers=OTHER).json()["items"] == []
    assert client.get("/v1/platform/sovereignty/evidence", headers=OTHER).json()["items"] == []
    assert client.put(f"/v1/platform/projects/{p['id']}/sovereignty", json={"sovereign": False}, headers=OTHER).status_code == 404
    assert client.get("/v1/platform/reservations", headers=DEV).status_code == 403              # tenant-level: admins only


def test_rafay_instance_adapter_is_not_built(monkeypatch):
    monkeypatch.setattr(config, "INSTANCE_ADAPTER", "rafay")
    monkeypatch.setattr(pa, "_instances", None)
    with pytest.raises(NotImplementedError, match="KubeVirt"):
        pa.get_instances().launch("o", "p", "i", {})
