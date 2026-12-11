"""Bare metal: self-service (B.7), images (B.4), acceptance (B.5), tenant isolation (B.3), metering (B.8).

E5 (acceptance to billing: ledger start time equals the acceptance report time) and E13 (bare-metal isolation: a
network test between two bare-metal tenants fails as designed) are here, with tenant isolation (SPEC.md test 1) for
every new customer-facing resource.
"""
from datetime import datetime, timezone

from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.products.baremetal.adapters import lifecycle as lc, network as nw
from app.products.baremetal.adapters.validation import get_scanner, get_validation
from app.products.baremetal.models import Acceptance

from .bm_helpers import FROM_TO, OPERATOR, bm, detail, hosts, order, q, tenant  # noqa: F401  (fixtures)
from .conftest import ADMIN, APP, DEV, OTHER

SHA = "a" * 64


def collect(client):
    r = client.post("/v1/internal/usage/collect", json=FROM_TO, headers=OPERATOR)
    assert r.status_code == 200, r.text


def ledger(org_id, alloc_id):
    with SessionLocal() as db:
        return list(db.scalars(select(models.UsageEvent).where(models.UsageEvent.organisation_id == org_id,
                                                               models.UsageEvent.resource_id == alloc_id)))


def utc(t):
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def test_provision_reboot_reimage_release_with_no_manual_step(client, bm):                        # B.7, B.4
    p = bm["project"]
    a = order(client, p, DEV, name="trainer", nodes=2, term="reserved", term_months=12)
    assert (a["nodes"], a["gpus"], a["sku"], a["term"], a["term_months"]) == (2, 16, "node.H200.bare_metal", "reserved", 12)
    d = detail(client, p, a["id"], DEV)
    assert len(d["hosts"]) == 2 and all(h["gpu_type"] == "H200" and h["power_state"] == "On" for h in d["hosts"])
    images = {i["name"]: i for i in client.get("/v1/bare-metal/images", params=q(p), headers=DEV).json()["items"]}
    assert d["image_id"] == images["ubuntu-22.04-gpu-hardened"]["id"] and images["ubuntu-22.04-gpu-hardened"]["hardened"]

    mock = lc.get_lifecycle()
    mock.calls.clear()
    r = client.post(f"/v1/bare-metal/{a['id']}/reboot", params=q(p), json={"host_id": d["hosts"][0]["id"]}, headers=DEV)
    assert r.status_code == 200 and len(r.json()["hosts"]) == 1
    assert [c[0] for c in mock.calls] == ["power"] and mock.calls[0][2] == "ForceRestart"

    # Reimage refuses images that have not passed their scan, then accepts a scanned one.
    pending = images["ubuntu-24.04-gpu-hardened-next"]
    r = client.post(f"/v1/bare-metal/{a['id']}/reimage", params=q(p), json={"image_id": pending["id"]}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "image_not_scanned"
    mine = client.post("/v1/bare-metal/images", params=q(p), headers=DEV, json={
        "name": "our-image", "os": "Ubuntu 22.04 custom", "url": "https://images.example.test/our.qcow2",
        "checksum_sha256": SHA, "supported_server_types": ["HGX-H200-8GPU"]})
    assert mine.status_code == 201 and mine.json()["kind"] == "customer" and mine.json()["scan_status"] == "pending"
    r = client.post(f"/v1/bare-metal/{a['id']}/reimage", params=q(p), json={"image_id": mine.json()["id"]}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "image_not_scanned"
    assert client.post(f"/v1/bare-metal/images/{mine.json()['id']}/scan", params=q(p), headers=DEV).json()["scan_status"] == "passed"
    mock.calls.clear()
    r = client.post(f"/v1/bare-metal/{a['id']}/reimage", params=q(p), json={"image_id": mine.json()["id"]}, headers=DEV)
    assert r.status_code == 200 and all(h["image_id"] == mine.json()["id"] for h in r.json()["hosts"])
    assert ("set_boot", "Pxe") in {(c[0], c[2]) for c in mock.calls if c[0] == "set_boot"}
    assert detail(client, p, a["id"], DEV)["image_id"] == mine.json()["id"]

    # A failed scan and an unsupported server type are refused too.
    bad = client.post("/v1/bare-metal/images", params=q(p), headers=DEV, json={
        "name": "vulnerable", "os": "Linux", "url": "https://images.example.test/v.qcow2", "checksum_sha256": "b" * 64,
        "supported_server_types": ["HGX-H200-8GPU"]}).json()
    get_scanner().findings["b" * 64] = [{"id": "CVE-2026-0001", "severity": "critical"}]
    assert client.post(f"/v1/bare-metal/images/{bad['id']}/scan", params=q(p), headers=DEV).json()["scan_status"] == "failed"
    assert client.post(f"/v1/bare-metal/{a['id']}/reimage", params=q(p), json={"image_id": bad["id"]}, headers=DEV).status_code == 409
    b200 = client.post("/v1/bare-metal/images", params=q(p), headers=DEV, json={
        "name": "b200-only", "os": "Linux", "url": "oci://images.example.test/b", "checksum_sha256": "c" * 64,
        "supported_server_types": ["HGX-B200-8GPU"]}).json()
    client.post(f"/v1/bare-metal/images/{b200['id']}/scan", params=q(p), headers=DEV)
    r = client.post(f"/v1/bare-metal/{a['id']}/reimage", params=q(p), json={"image_id": b200["id"]}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "image_not_supported"
    assert client.post("/v1/bare-metal", params=q(p), json={"name": "x2", "gpu_type": "H200", "nodes": 1, "image_id": pending["id"]},
                       headers=DEV).json()["error"]["code"] == "image_not_scanned"

    rel = client.delete(f"/v1/bare-metal/{a['id']}", params=q(p), headers=DEV)
    assert rel.status_code == 200 and rel.json()["status"] == "released"
    assert sorted(h["state"] for h in hosts(client, gpu_type="H200")) == ["tenant_ready"] * 4
    assert client.post(f"/v1/bare-metal/{a['id']}/reboot", params=q(p), headers=DEV).status_code == 409


def test_quota_capacity_and_roles(client, bm):                                                    # B.7
    p = bm["project"]
    r = client.post("/v1/bare-metal", params=q(p), json={"name": "big", "gpu_type": "H200", "nodes": 4}, headers=DEV)
    assert r.status_code == 403 and r.json()["error"]["code"] == "quota_exceeded"              # 32 GPUs > 24, as today
    r = client.post("/v1/bare-metal", params=q(p), json={"name": "none", "gpu_type": "B200", "nodes": 1}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "capacity_unavailable"        # no B200 in the regional pools
    get_validation().fail_validation.add("SN-H100-0001")                                       # one H100 fails validation
    r = client.post("/v1/bare-metal", params=q(p), json={"name": "pair", "gpu_type": "H100", "nodes": 2}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "insufficient_capacity"
    states = {h["serial"]: h["state"] for h in hosts(client, gpu_type="H100")}
    assert states == {"SN-H100-0001": "tenant_ready", "SN-H100-0002": "tenant_ready"}          # nothing half-done is kept
    a = order(client, p, DEV, name="one", gpu_type="H100", nodes=1)
    assert [h["serial"] for h in detail(client, p, a["id"], DEV)["hosts"]] == ["SN-H100-0002"]
    assert {h["serial"]: h["state"] for h in hosts(client, gpu_type="H100")}["SN-H100-0001"] == "failed"
    # The application group has no bare-metal role: hidden. Developers cannot accept (manage) for the organisation.
    assert client.get(f"/v1/bare-metal/{a['id']}", params=q(p), headers=APP).status_code == 404
    assert client.post(f"/v1/bare-metal/{a['id']}/accept", params=q(p), headers=DEV).status_code == 403


def test_e5_ledger_starts_at_the_acceptance_time(client, bm):                                      # E5
    """A contract customer's allocation awaits acceptance; billing starts at exactly the signed acceptance time."""
    clock = bm["clock"]
    org_id, p, who = tenant(client, "Bigco", billing_mode="contract")
    a = order(client, p, who, name="cluster-1", nodes=2)
    assert a["acceptance"] == "pending" and a["accepted_at"] is None
    report_id = detail(client, p, a["id"], who)["acceptance_report_id"]
    pending = client.get(f"/v1/bare-metal/acceptance-reports/{report_id}", params=q(p), headers=who).json()
    assert pending["status"] == "pending" and len(pending["validation"]) == 2
    assert all(v["passed"] for v in pending["validation"].values())
    clock.t += 2 * 3600                       # validation report reviewed for two hours: not billable
    collect(client)
    assert ledger(org_id, a["id"]) == []

    r = client.post(f"/v1/bare-metal/{a['id']}/accept", params=q(p), headers=who)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["status"] == "accepted" and rep["accepted_by"] == "admin@bigco.test"
    assert rep["document_uri"] == f"/v1/bare-metal/acceptance-reports/{rep['id']}"
    accepted_at = datetime.fromisoformat(rep["accepted_at"])
    assert accepted_at.timestamp() == clock.t
    clock.t += 3 * 3600
    collect(client)
    [event] = ledger(org_id, a["id"])
    assert utc(event.ts_start) == accepted_at                              # E5: ledger start == acceptance report time
    assert float(event.quantity) == 2 * 3 * 3600 and event.sku == "node.H200.bare_metal"
    with SessionLocal() as db:
        row = db.scalar(select(Acceptance).where(Acceptance.id == rep["id"]))
        assert (row.cluster_id, row.organisation_id, utc(row.accepted_at)) == (a["id"], org_id, accepted_at)   # SPEC.md 17.5

    v = client.get(f"/v1/bare-metal/acceptance-reports/{rep['id']}/verify", params=q(p), headers=who).json()
    assert v["valid"] and v["accepted_at"] == rep["accepted_at"]
    key = client.get("/v1/bare-metal/signing-key", headers=who).json()
    assert key["algorithm"] == "Ed25519" and key["key_id"] == rep["key_id"] and "PUBLIC KEY" in key["public_key_pem"]
    # The signature is checkable outside the platform with the published key.
    import base64

    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    load_pem_public_key(key["public_key_pem"].encode()).verify(base64.b64decode(rep["signature"]), rep["payload"].encode())
    assert '"accepted_at":"%s"' % rep["accepted_at"] in rep["payload"]
    with SessionLocal() as db:                 # tampering with the stored report breaks the signature
        row = db.get(Acceptance, rep["id"])
        row.payload = row.payload.replace("cluster-", "cluster-").replace('"nodes":2', '"nodes":1')
        db.commit()
    assert not client.get(f"/v1/bare-metal/acceptance-reports/{rep['id']}/verify", params=q(p), headers=who).json()["valid"]


def test_e5_self_service_is_accepted_when_validation_passes(client, bm):                           # E5, B.8
    clock = bm["clock"]
    a = order(client, bm["project"], DEV, name="selfserve", nodes=1)
    assert a["acceptance"] == "accepted" and datetime.fromisoformat(a["accepted_at"]).timestamp() == clock.t
    clock.t += 3600
    collect(client)
    [event] = ledger(bm["org_id"], a["id"])
    assert utc(event.ts_start) == datetime.fromisoformat(a["accepted_at"]) and float(event.quantity) == 3600
    # B.8: the ledger matches the allocation records (host assignment intervals).
    rec = client.get("/v1/internal/bare-metal/usage-reconciliation", params={"organisation_id": bm["org_id"], **FROM_TO},
                     headers=OPERATOR).json()["items"]
    assert [(r["allocation_id"], r["allocation_node_seconds"], r["ledger_node_seconds"], r["matches"]) for r in rec] == [
        (a["id"], 3600.0, 3600.0, True)]


def test_e13_two_tenants_cannot_reach_each_other(client, bm):                                     # E13, B.3
    _, p_a, a_who = tenant(client, "Alpha")
    _, p_b, b_who = tenant(client, "Beta")
    org_a = client.get("/v1/organisation", headers=a_who).json()["id"]
    org_b = client.get("/v1/organisation", headers=b_who).json()["id"]
    order(client, p_a, a_who, name="a-nodes", nodes=2)
    order(client, p_b, b_who, name="b-nodes", nodes=2)
    net_a = client.get("/v1/bare-metal/network", params=q(p_a), headers=a_who).json()["network"]
    net_b = client.get("/v1/bare-metal/network", params=q(p_b), headers=b_who).json()["network"]
    assert net_a["vni"] != net_b["vni"] and net_a["ib_partition_key"] != net_b["ib_partition_key"] and net_a["vlan"] != net_b["vlan"]
    check = client.post("/v1/internal/bare-metal/isolation-check", json={"organisation_ids": [org_a, org_b]}, headers=OPERATOR).json()
    assert check["passed"] and check["cross_tenant_probes"] == 8
    assert all(not pr["reachable"] for pr in check["probes"] if not pr["same_tenant"])         # the test fails as designed
    assert all(pr["reachable"] for pr in check["probes"] if pr["same_tenant"])
    # The check is not vacuous: a fabric that leaks one of B's hosts into A's overlay is caught.
    b_host = next(h for h in hosts(client) if h["organisation_id"] == org_b)
    nw.get_network().attach(b_host["id"], net_a["vni"], int(net_a["ib_partition_key"], 16))
    assert not client.post("/v1/internal/bare-metal/isolation-check", json={"organisation_ids": [org_a, org_b]},
                           headers=OPERATOR).json()["passed"]


def test_tenant_isolation_for_every_bare_metal_resource(client, bm):                               # SPEC.md test 1
    p = bm["project"]
    a = order(client, p, DEV, name="mine", nodes=1)
    d = detail(client, p, a["id"], DEV)
    img = client.post("/v1/bare-metal/images", params=q(p), headers=DEV, json={
        "name": "harbour-image", "os": "Linux", "url": "https://images.example.test/a.qcow2", "checksum_sha256": SHA,
        "supported_server_types": ["HGX-H200-8GPU"]}).json()
    client.delete(f"/v1/bare-metal/{a['id']}", params=q(p), headers=DEV)
    [san_id] = detail(client, p, a["id"], DEV)["sanitisation_report_ids"]
    rid = d["acceptance_report_id"]

    _, theirs, who = tenant(client, "Rival")
    # Another organisation, with its own project id or with ours, sees none of it.
    for headers, proj in ((who, theirs), (who, p), (OTHER, p)):
        for path in (f"/v1/bare-metal/{a['id']}", f"/v1/bare-metal/acceptance-reports/{rid}",
                     f"/v1/bare-metal/acceptance-reports/{rid}/verify", f"/v1/bare-metal/sanitisation-reports/{san_id}",
                     f"/v1/bare-metal/sanitisation-reports/{san_id}/verify"):
            assert client.get(path, params=q(proj), headers=headers).status_code == 404, (path, proj["id"])
        for path in (f"/v1/bare-metal/{a['id']}/reboot", f"/v1/bare-metal/{a['id']}/accept",
                     f"/v1/bare-metal/images/{img['id']}/scan"):
            assert client.post(path, params=q(proj), headers=headers).status_code == 404, (path, proj["id"])
        r = client.post(f"/v1/bare-metal/{a['id']}/reimage", params=q(proj), json={"image_id": img["id"]}, headers=headers)
        assert r.status_code == 404
    names = {i["name"] for i in client.get("/v1/bare-metal/images", params=q(theirs), headers=who).json()["items"]}
    assert "harbour-image" not in names and "ubuntu-22.04-gpu-hardened" in names       # platform images are shared
    b = order(client, theirs, who, name="theirs", nodes=1)
    r = client.post(f"/v1/bare-metal/{b['id']}/reimage", params=q(theirs), json={"image_id": img["id"]}, headers=who)
    assert r.status_code == 404                                                       # our image is not theirs to use
    assert client.get("/v1/bare-metal/network", params=q(theirs), headers=who).json()["network"]["vni"] != \
        client.get("/v1/bare-metal/network", params=q(p), headers=DEV).json()["network"]["vni"]
    assert client.get("/v1/bare-metal/tickets", params=q(theirs), headers=who).json()["items"] == []
    # The host that served us now serves them: our sanitisation report is not visible through their allocation.
    assert client.get(f"/v1/bare-metal/{b['id']}", params=q(theirs), headers=who).json()["sanitisation_report_ids"] == []
