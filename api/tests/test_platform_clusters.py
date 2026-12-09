"""C.2 self-service cluster lifecycle, C.7 upgrade and rollback, C.12 regions and fail-over.
Programme tests E4 (create, scale, upgrade, delete; no orphaned resources), E10 (failure drill within the SLO) and
E3 (tenant isolation for clusters)."""
import pytest

from app import config
from app.adapters.orchestration import get_orchestration
from app.products.platform import adapters as pa
from app.products.platform.catalogue import get_catalogue

from .conftest import ADMIN, APP, DEV, OTHER
from .platform_util import OPERATOR, bank_project, clock, err, get_cluster, make_cluster, q  # noqa: F401


def advance(clock, seconds=31):
    clock.t += seconds


def test_cluster_lifecycle_leaves_no_orphans(client, clock):                                      # E4
    p = bank_project(client)
    mock = pa.get_clusters()
    c = make_cluster(client, p, shape="k8s-h200-small")
    assert (c["status"], c["nodes"], c["gpus"], c["region"], c["version"]) == ("provisioning", 1, 8, "au-syd-1", "1.32")
    assert {v["kind"] for v in mock.inventory.values()} == {"control-plane", "load-balancer", "volume", "node"}
    assert client.post(f"/v1/platform/clusters/{c['id']}/scale", params=q(p), json={"nodes": 2}, headers=ADMIN).json()["error"]["code"] == "cluster_busy"
    advance(clock)
    assert get_cluster(client, p, c)["status"] == "ready"
    # attached to the project like a cluster made in the projects form
    assert c["id"] in [x["id"] for x in client.get(f"/v1/projects/{p['id']}", headers=ADMIN).json()["clusters"]]
    assert ("attach_cluster",) == get_orchestration().calls[-1][:1]

    r = client.post(f"/v1/platform/clusters/{c['id']}/scale", params=q(p), json={"nodes": 3}, headers=DEV)   # scale
    assert r.status_code == 200 and r.json()["status"] == "scaling" and r.json()["gpus"] == 24
    advance(clock)
    assert sum(1 for v in mock.inventory.values() if v["kind"] == "node") == 3
    r = client.post(f"/v1/platform/clusters/{c['id']}/scale", params=q(p), json={"nodes": 1}, headers=DEV)
    advance(clock)
    assert sum(1 for v in mock.inventory.values() if v["kind"] == "node") == 1

    r = client.post(f"/v1/platform/clusters/{c['id']}/upgrade", params=q(p), json={"version": "1.33"}, headers=DEV)  # upgrade
    assert r.status_code == 200 and r.json()["status"] == "upgrading"
    advance(clock)
    got = get_cluster(client, p, c)
    assert (got["status"], got["version"], got["previous_version"]) == ("ready", "1.33", "1.32")

    r = client.delete(f"/v1/platform/clusters/{c['id']}", params=q(p), headers=DEV)                    # delete
    assert r.status_code == 200 and r.json()["status"] == "deleted"
    assert mock.inventory == {} and mock.orphans() == []
    assert client.get("/v1/platform/clusters", params=q(p), headers=ADMIN).json()["items"] == []
    assert client.get(f"/v1/projects/{p['id']}", headers=ADMIN).json()["clusters"] == []
    assert client.delete(f"/v1/platform/clusters/{c['id']}", params=q(p), headers=DEV).status_code == 200   # idempotent
    history = client.get("/v1/platform/clusters", params=q(p, include_deleted=True), headers=ADMIN).json()["items"]
    assert [(x["id"], x["status"]) for x in history] == [(c["id"], "deleted")] and history[0]["deleted_at"]


def test_two_clusters_delete_one_keeps_the_other(client, clock):
    p = bank_project(client)
    a = make_cluster(client, p, name="aa")
    b = make_cluster(client, p, name="bb", shape="k8s-h100-small")
    client.delete(f"/v1/platform/clusters/{a['id']}", params=q(p), headers=ADMIN)
    mock = pa.get_clusters()
    assert mock.orphans() == [] and {v["cluster"] for v in mock.inventory.values()} == {f"rafay-cl-{b['id'][:8]}"}


def test_shape_version_and_name_validation(client, clock):
    p = bank_project(client)
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "x1", "shape": "huge"}, headers=ADMIN)) == "invalid_request"
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "x1", "shape": "k8s-h200-small", "nodes": 9}, headers=ADMIN)) == "invalid_request"
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "x1", "shape": "k8s-h200-small", "version": "1.20"}, headers=ADMIN)) == "invalid_request"
    make_cluster(client, p, name="x1")
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "x1", "shape": "k8s-h200-small"}, headers=ADMIN)) == "already_exists"
    # Slurm shapes need the slurm service in the project
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "s1", "shape": "slurm-h100-small"}, headers=ADMIN)) == "service_not_enabled"


def test_roles(client, clock):
    p = bank_project(client)
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    client.post(f"/v1/projects/{p['id']}/role-bindings", json={"principal_type": "group", "principal_id": groups["Applications"],
                                                                "role": "viewer"}, headers=ADMIN)
    c = make_cluster(client, p)
    assert client.get("/v1/platform/clusters", params=q(p), headers=APP).status_code == 200
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "x2", "shape": "k8s-h200-small"}, headers=APP)) == "role_not_allowed"
    assert err(client.delete(f"/v1/platform/clusters/{c['id']}", params=q(p), headers=APP)) == "role_not_allowed"


def test_upgrade_failure_and_rollback(client, clock):                                               # C.7
    p = bank_project(client)
    c = make_cluster(client, p)
    advance(clock)
    url = f"/v1/platform/clusters/{c['id']}"
    assert err(client.post(f"{url}/rollback", params=q(p), headers=DEV)) == "invalid_request"          # nothing to go back to
    assert err(client.post(f"{url}/upgrade", params=q(p), json={"version": "1.31"}, headers=DEV)) == "invalid_request"   # no downgrades
    pa.get_clusters().fail_next_upgrade = True
    client.post(f"{url}/upgrade", params=q(p), json={"version": "1.33"}, headers=DEV)
    advance(clock)
    got = get_cluster(client, p, c)
    assert (got["status"], got["version"]) == ("upgrade_failed", "1.32")
    client.post(f"{url}/rollback", params=q(p), headers=DEV)                                          # recover the failed upgrade
    advance(clock)
    assert (get_cluster(client, p, c)["status"], get_cluster(client, p, c)["version"]) == ("ready", "1.32")
    client.post(f"{url}/upgrade", params=q(p), json={"version": "1.33"}, headers=DEV)                 # upgrade, then roll back
    advance(clock)
    assert get_cluster(client, p, c)["version"] == "1.33"
    r = client.post(f"{url}/rollback", params=q(p), headers=DEV)
    assert r.json()["status"] == "rolling_back"
    advance(clock)
    got = get_cluster(client, p, c)
    assert (got["status"], got["version"], got["previous_version"]) == ("ready", "1.32", None)


def test_node_failure_drill_recovers_within_slo(client, clock):                                       # E10
    p = bank_project(client)
    c = make_cluster(client, p, shape="k8s-h200-medium")
    advance(clock)
    nodes_before = {r for r, v in pa.get_clusters().inventory.items() if v["kind"] == "node"}
    r = client.post("/v1/internal/platform/drills/node-failure", json={"cluster_id": c["id"]}, headers=OPERATOR)
    assert r.status_code == 200
    failed = r.json()["failed_node"]
    got = get_cluster(client, p, c)
    assert got["status"] == "degraded" and got["failed_nodes"] == 1 and got["incidents"][0]["recovered_at"] is None
    slo = get_catalogue().sla("managed-kubernetes").node_recovery_minutes * 60
    clock.t += slo                                                       # the SLO window passes on the mock clock
    got = get_cluster(client, p, c)
    incident = got["incidents"][0]
    assert got["status"] == "ready" and got["failed_nodes"] == 0 and got["nodes"] == 2
    assert incident["recovery_seconds"] is not None and incident["recovery_seconds"] <= slo
    nodes_after = {r for r, v in pa.get_clusters().inventory.items() if v["kind"] == "node"}
    assert failed not in nodes_after and len(nodes_after) == 2 and nodes_after != nodes_before
    assert pa.get_clusters().orphans() == []


def test_region_outage_and_failover(client, clock):                                                   # C.12, E10
    p = bank_project(client)
    c = make_cluster(client, p)
    advance(clock)
    client.post("/v1/internal/platform/drills/region-outage", json={"region": "au-syd-1"}, headers=OPERATOR)
    assert get_cluster(client, p, c)["status"] == "unavailable"
    r = client.post(f"/v1/platform/clusters/{c['id']}/failover", params=q(p), json={"region": "au-mel-1"}, headers=DEV)
    assert r.status_code == 200, r.text
    assert (r.json()["region"], r.json()["control_plane_region"], r.json()["status"]) == ("au-mel-1", "au-mel-1", "failing_over")
    advance(clock)
    got = get_cluster(client, p, c)
    assert got["status"] == "ready"
    outage = next(i for i in got["incidents"] if i["kind"] == "region_outage")
    assert outage["recovery_seconds"] <= get_catalogue().sla("managed-kubernetes").region_failover_minutes * 60
    mock = pa.get_clusters()
    assert {v["region"] for v in mock.inventory.values()} == {"au-mel-1"} and mock.orphans() == []
    assert err(client.post(f"/v1/platform/clusters/{c['id']}/failover", params=q(p), json={"region": "au-mel-1"}, headers=DEV)) == "invalid_request"
    # H200 is not offered in Seoul
    assert err(client.post(f"/v1/platform/clusters/{c['id']}/failover", params=q(p), json={"region": "kr-sel-1"}, headers=DEV)) == "not_offered_in_region"


def test_placement_in_second_region(client, clock):                                                    # C.12
    p = bank_project(client)
    c = make_cluster(client, p, region="au-mel-1")
    assert c["region"] == "au-mel-1"
    assert err(client.post("/v1/platform/clusters", params=q(p), json={"name": "x9", "shape": "k8s-h200-small", "region": "mars-1"},
                           headers=ADMIN)) == "invalid_request"


def test_tenant_isolation_for_clusters(client, clock):                                                 # E3
    p = bank_project(client)
    c = make_cluster(client, p)
    for call in (lambda: client.get("/v1/platform/clusters", params=q(p), headers=OTHER),
                 lambda: client.get(f"/v1/platform/clusters/{c['id']}", params=q(p), headers=OTHER),
                 lambda: client.post(f"/v1/platform/clusters/{c['id']}/scale", params=q(p), json={"nodes": 2}, headers=OTHER),
                 lambda: client.delete(f"/v1/platform/clusters/{c['id']}", params=q(p), headers=OTHER)):
        assert call().status_code == 404
    assert pa.get_clusters().inventory                                   # nothing was deleted


def test_rafay_cluster_adapter_is_not_built(monkeypatch):
    monkeypatch.setattr(config, "CLUSTER_ADAPTER", "rafay")
    monkeypatch.setattr(pa, "_clusters", None)
    with pytest.raises(NotImplementedError, match="Rafay"):
        pa.get_clusters().create("o", "c", {})


def test_a_provisioning_cluster_says_when_it_will_be_ready(client, clock):
    """Workloads on a cluster still provisioning answer with the time left, not a bare 'not ready'; the list shows it."""
    from .workloads_support import entitle
    entitle(client, ADMIN)
    p = bank_project(client, services=("k8s", "jobs"), name="queues")
    c = make_cluster(client, p, name="q-k8s")
    assert c["status"] == "provisioning"
    listed = client.get("/v1/platform/clusters", params=q(p), headers=ADMIN).json()["items"]
    assert [(x["name"], x["status"], x["ready_in_seconds"]) for x in listed] == [("q-k8s", "provisioning", 30)]
    clock.t += 10
    r = client.get("/v1/workloads/queue/manifests", params=q(p), headers=DEV)
    assert r.status_code == 409 and err(r) == "cluster_not_ready"
    assert r.json()["error"]["message"] == "Cluster q-k8s is still provisioning; ready in about 1 min. Try again when it is ready."
    clock.t += 30
    assert client.get("/v1/workloads/queue/manifests", params=q(p), headers=DEV).status_code == 200
    assert get_cluster(client, p, c)["ready_in_seconds"] is None
    assert client.get("/v1/platform/clusters", params=q(p), headers=OTHER).status_code in (403, 404)
