"""Bare metal: break-fix automation (B.9) and migration of manually provisioned customers (B.10), with metering
across a host swap (B.8)."""
from datetime import datetime, timedelta, timezone

from app.products.baremetal.adapters import inventory as inv
from app.products.baremetal.adapters.validation import get_validation

from .bm_helpers import FROM_TO, OPERATOR, T0, bm, detail, hosts, order, q, tenant  # noqa: F401  (fixtures)
from .conftest import DEV, OTHER
from .test_baremetal_service import collect, ledger, utc

LEGACY_HOSTS = [{"name": "legacy-01", "serial": "LEG-0001", "rack": "R20", "bmc_address": "10.40.0.1", "gpu_type": "B200"},
                {"name": "legacy-02", "serial": "LEG-0002", "rack": "R20", "bmc_address": "10.40.0.2", "gpu_type": "B200"}]


def health(client, *events):
    r = client.post("/v1/internal/bare-metal/health-events", json={"events": list(events)}, headers=OPERATOR)
    assert r.status_code == 200, r.text
    return r.json()["results"]


def test_failed_node_is_replaced_without_customer_action(client, bm):                              # B.9, B.8
    p, clock = bm["project"], bm["clock"]
    a = order(client, p, DEV, name="train", nodes=2)
    before = detail(client, p, a["id"], DEV)["hosts"]
    clock.t += 3600
    assert health(client, {"serial": before[0]["serial"], "code": "XID_13", "gpu_index": 3})[0]["action"] == "recorded"
    [res] = health(client, {"serial": before[0]["serial"], "code": "XID 79", "gpu_index": 3})     # GPU fell off the bus
    assert res["action"] == "drained" and res["replacement"]
    after = detail(client, p, a["id"], DEV)["hosts"]
    assert len(after) == 2 and before[0]["id"] not in {h["id"] for h in after} and before[1] in after
    failed = client.get(f"/v1/internal/bare-metal/hosts/{before[0]['id']}", headers=OPERATOR).json()
    assert failed["state"] == "failed" and failed["needs_sanitisation"] and failed["organisation_id"] is None
    [t] = client.get("/v1/bare-metal/tickets", params=q(p), headers=DEV).json()["items"]
    assert (t["allocation_id"], t["host_id"], t["reason"], t["status"]) == (a["id"], before[0]["id"], "XID_79", "replaced")
    assert client.get("/v1/bare-metal/tickets", params=q(p), headers=OTHER).status_code == 404
    clock.t += 3600
    collect(client)
    [event] = ledger(bm["org_id"], a["id"])                       # still one line for the allocation and day
    assert float(event.quantity) == 2 * 2 * 3600                  # two nodes for two hours, across the swap
    rec = client.get("/v1/internal/bare-metal/usage-reconciliation", params={"organisation_id": bm["org_id"], **FROM_TO},
                     headers=OPERATOR).json()["items"]
    assert rec[0]["matches"] and rec[0]["allocation_node_seconds"] == 4 * 3600


def test_replacement_waits_for_capacity_then_fills(client, bm):                                    # B.9
    p = bm["project"]
    a = order(client, p, DEV, name="big", nodes=3)               # three of the four H200s
    hs = detail(client, p, a["id"], DEV)["hosts"]
    assert health(client, {"host_id": hs[0]["id"], "code": "ECC_DBE"})[0]["replacement"]   # takes the spare
    [res] = health(client, {"host_id": hs[1]["id"], "source": "bmc", "code": "NODE_DOWN"})
    assert res["action"] == "drained" and res["replacement"] is None
    assert len(detail(client, p, a["id"], DEV)["hosts"]) == 2
    tickets = client.get("/v1/bare-metal/tickets", params=q(p), headers=DEV).json()["items"]
    assert sorted(t["status"] for t in tickets) == ["awaiting_capacity", "replaced"]
    # New capacity arrives in the inventory; the lifecycle pass onboards it and fills the ticket.
    inv.get_inventory().items.append(inv.Device("99", "h200-new", "SN-H200-NEW", "syd1", "syd1-h200-r9", "10.10.9.9",
                                                "H200", 8, "HGX-H200-8GPU"))
    assert client.post("/v1/internal/bare-metal/reconcile", headers=OPERATOR).json()["tickets_filled"] == 1
    assert "SN-H200-NEW" in {h["serial"] for h in detail(client, p, a["id"], DEV)["hosts"]}
    assert len(detail(client, p, a["id"], DEV)["hosts"]) == 3
    # An event for an idle host fails it out of the pool; an unknown serial is reported, not guessed.
    assert not hosts(client, gpu_type="H200", state="tenant_ready")       # every healthy H200 is in use
    h100 = hosts(client, gpu_type="H100")[0]
    assert health(client, {"host_id": h100["id"], "code": "XID_48"})[0]["action"] == "failed"
    assert health(client, {"serial": "NOPE", "code": "XID_79"})[0]["action"] == "unknown_host"
    op = client.get("/v1/internal/bare-metal/tickets", params={"status": "open"}, headers=OPERATOR).json()["items"]
    assert [t["host_id"] for t in op] == [h100["id"]] and op[0]["organisation_id"] is None


def test_migration_moves_legacy_customers_onto_the_automated_path(client, bm):                     # B.10, E5
    clock = bm["clock"]
    org_id, p, who = tenant(client, "Oldco", billing_mode="contract")
    r = client.post("/v1/internal/bare-metal/legacy", headers=OPERATOR, json={
        "organisation_id": org_id, "project_id": p["id"], "name": "contract-1", "hosts": LEGACY_HOSTS})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["provisioning"] == "manual" and a["nodes"] == 2 and a["acceptance"] == "not_applicable"
    rep = client.get("/v1/internal/bare-metal/migrations/report", headers=OPERATOR).json()
    assert not rep["no_manual_hosts_remain"] and len(rep["manual_hosts_remaining"]) == 2
    assert client.delete(f"/v1/bare-metal/{a['id']}", params=q(p), headers=who).json()["error"]["code"] == "manual_allocation"
    assert client.post(f"/v1/bare-metal/{a['id']}/reboot", params=q(p), headers=who).status_code == 409
    # Another organisation's project id does not fit the organisation.
    other = client.get("/v1/projects", headers=DEV).json()
    other_p = (other["items"] if isinstance(other, dict) else other)[0]["id"]
    assert client.post("/v1/internal/bare-metal/legacy", headers=OPERATOR, json={
        "organisation_id": org_id, "project_id": other_p, "name": "x1", "hosts": LEGACY_HOSTS}).status_code == 404

    start = datetime.fromtimestamp(T0, timezone.utc) + timedelta(hours=1)
    bad = client.post("/v1/internal/bare-metal/migrations", headers=OPERATOR, json={
        "allocation_id": a["id"], "starts_at": start.isoformat(), "ends_at": start.isoformat()})
    assert bad.status_code == 422
    w = client.post("/v1/internal/bare-metal/migrations", headers=OPERATOR, json={
        "allocation_id": a["id"], "starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=2)).isoformat()}).json()
    early = client.post(f"/v1/internal/bare-metal/migrations/{w['id']}/run", headers=OPERATOR)
    assert early.status_code == 409 and early.json()["error"]["code"] == "outside_window"

    clock.t += 1.5 * 3600                                         # inside the planned window
    done = client.post(f"/v1/internal/bare-metal/migrations/{w['id']}/run", headers=OPERATOR).json()
    assert done["status"] == "done" and all(x["ok"] for x in done["detail"])
    rep = client.get("/v1/internal/bare-metal/migrations/report", headers=OPERATOR).json()
    assert rep["no_manual_hosts_remain"] and rep["windows"]["done"] == 1
    d = detail(client, p, a["id"], who)
    assert d["provisioning"] == "automated" and d["acceptance"] == "accepted" and len(d["hosts"]) == 2
    assert datetime.fromisoformat(d["accepted_at"]).timestamp() == clock.t
    assert client.get("/v1/bare-metal/network", params=q(p), headers=who).json()["network"]["vni"]
    clock.t += 3600
    collect(client)
    [event] = ledger(org_id, a["id"])
    assert utc(event.ts_start) == datetime.fromisoformat(d["accepted_at"]) and float(event.quantity) == 2 * 3600
    again = client.post(f"/v1/internal/bare-metal/migrations/{w['id']}/run", headers=OPERATOR)
    assert again.status_code == 409
    # On the automated path the customer releases it themselves, and the hosts are sanitised into the pool.
    assert client.delete(f"/v1/bare-metal/{a['id']}", params=q(p), headers=who).json()["status"] == "released"
    assert {h["state"] for h in hosts(client, gpu_type="B200")} == {"tenant_ready"}
    plan_auto = client.post("/v1/internal/bare-metal/migrations", headers=OPERATOR, json={
        "allocation_id": a["id"], "starts_at": start.isoformat(), "ends_at": (start + timedelta(hours=9)).isoformat()})
    assert plan_auto.status_code == 409


def test_failed_migration_leaves_the_host_manual(client, bm):                                      # B.10
    clock = bm["clock"]
    org_id, p, who = tenant(client, "Slowco", billing_mode="contract")
    a = client.post("/v1/internal/bare-metal/legacy", headers=OPERATOR, json={
        "organisation_id": org_id, "project_id": p["id"], "name": "contract-2", "hosts": LEGACY_HOSTS[:1]}).json()
    get_validation().fail_validation.add("LEG-0001")
    now = datetime.fromtimestamp(clock.t, timezone.utc)
    w = client.post("/v1/internal/bare-metal/migrations", headers=OPERATOR, json={
        "allocation_id": a["id"], "starts_at": now.isoformat(), "ends_at": (now + timedelta(hours=4)).isoformat()}).json()
    res = client.post(f"/v1/internal/bare-metal/migrations/{w['id']}/run", headers=OPERATOR).json()
    assert res["status"] == "failed" and not res["detail"][0]["ok"]
    rep = client.get("/v1/internal/bare-metal/migrations/report", headers=OPERATOR).json()
    assert [h["serial"] for h in rep["manual_hosts_remaining"]] == ["LEG-0001"] and rep["windows"]["failed"] == 1
    assert detail(client, p, a["id"], who)["provisioning"] == "manual"
