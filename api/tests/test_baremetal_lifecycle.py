"""Bare metal: inventory (B.1), lifecycle manager (B.2), sanitisation on release (B.6).

E12 (bare-metal lifecycle: a host goes from discovery to tenant-ready, then is sanitised on release) is here, with the
state machine's refusals, the NetBox client against recorded NetBox JSON and the Redfish client against sushy-tools'
emulator (fake driver) and recorded Redfish JSON.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.db import SessionLocal
from app.products.baremetal import service as bm_service
from app.products.baremetal.adapters import inventory as inv, lifecycle as lc
from app.products.baremetal.adapters.lifecycle import FIRMWARE_BASELINE
from app.products.baremetal.models import Host
from app.products.baremetal.statemachine import IllegalTransition, transition

from .bm_helpers import OPERATOR, bm, detail, hosts, order, q  # noqa: F401  (fixtures)
from .conftest import ADMIN, DEV, OTHER

FIXTURES = Path(__file__).parent / "fixtures"


def test_operator_routes_need_the_operator_key(client, bm):
    assert client.get("/v1/internal/bare-metal/hosts", headers=ADMIN).status_code == 403
    assert client.post("/v1/internal/bare-metal/reconcile", headers=DEV).status_code == 403
    assert client.post("/v1/internal/bare-metal/health-events", json={"events": [{"serial": "x", "code": "XID_79"}]},
                       headers=OTHER).status_code == 403


def test_e12_discovery_to_tenant_ready_then_sanitised_on_release(client, bm):                     # E12
    """A new host in the inventory reaches tenant_ready with no manual step, is allocated, and on release passes a
    signed sanitisation report before it is tenant_ready again."""
    inv._instance = inv.MockInventory("H200:1")
    sync = client.post("/v1/internal/bare-metal/inventory/sync", headers=OPERATOR).json()
    assert sync["created"] == 1
    [h] = hosts(client)
    assert h["state"] == "discovered" and h["serial"] == "SN-H200-0001" and h["rack"] and h["bmc_address"]
    r = client.post("/v1/internal/bare-metal/reconcile", headers=OPERATOR).json()
    assert r["onboarded"] == {"tenant_ready": 1}
    host = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()
    assert [(e["from"], e["to"]) for e in host["events"]] == [
        ("discovered", "firmware_baseline"), ("firmware_baseline", "burn_in"), ("burn_in", "tenant_ready")]
    assert host["firmware"] == FIRMWARE_BASELINE
    assert host["burn_in"][0]["suite"] == "burn_in" and host["burn_in"][0]["passed"]          # burn-in recorded per host
    assert inv.get_inventory().states[h["inventory_id"]] == "tenant_ready"                  # written back to NetBox

    a = order(client, bm["project"], DEV, nodes=1)
    assert a["status"] == "allocated" and a["acceptance"] == "accepted"
    d = detail(client, bm["project"], a["id"], DEV)
    assert [x["id"] for x in d["hosts"]] == [h["id"]] and "bmc_address" not in d["hosts"][0]
    assert hosts(client)[0]["state"] == "allocated"

    rel = client.delete(f"/v1/bare-metal/{a['id']}", params=q(bm["project"]), headers=DEV)
    assert rel.status_code == 200 and rel.json()["status"] == "released"
    host = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()
    assert [(e["from"], e["to"]) for e in host["events"]][-3:] == [
        ("tenant_ready", "allocated"), ("allocated", "sanitising"), ("sanitising", "tenant_ready")]
    assert host["organisation_id"] is None and not host["needs_sanitisation"]
    [rid] = detail(client, bm["project"], a["id"], DEV)["sanitisation_report_ids"]
    rep = client.get(f"/v1/bare-metal/sanitisation-reports/{rid}", params=q(bm["project"]), headers=DEV).json()
    assert rep["passed"] and {s["step"] for s in rep["steps"]} >= {"drive_secure_erase", "bmc_lockdown"}
    assert rep["measured_boot"]["matches_golden"]
    assert client.get(f"/v1/bare-metal/sanitisation-reports/{rid}/verify", params=q(bm["project"]), headers=DEV).json()["valid"]


def test_failed_sanitisation_keeps_the_host_out_of_the_pool(client, bm):                          # B.6
    a = order(client, bm["project"], DEV, nodes=1)
    [h] = detail(client, bm["project"], a["id"], DEV)["hosts"]
    bmc = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()["bmc_address"]
    lc.get_lifecycle().fail_sanitise.add(bmc)
    client.delete(f"/v1/bare-metal/{a['id']}", params=q(bm["project"]), headers=DEV)
    host = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()
    assert host["state"] == "failed" and host["needs_sanitisation"]
    # Repair: maintenance, then the automated path again; it is wiped before it becomes tenant_ready.
    lc.get_lifecycle().fail_sanitise.clear()
    for to in ("maintenance", "firmware_baseline"):
        assert client.post(f"/v1/internal/bare-metal/hosts/{h['id']}/transition", json={"to": to, "reason": "repaired"},
                           headers=OPERATOR).status_code == 200
    assert client.post(f"/v1/internal/bare-metal/hosts/{h['id']}/onboard", headers=OPERATOR).json()["state"] == "tenant_ready"
    events = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()["events"]
    assert [(e["from"], e["to"]) for e in events][-2:] == [("burn_in", "sanitising"), ("sanitising", "tenant_ready")]


def test_illegal_transitions_are_refused(client, bm):                                             # B.2
    client.post("/v1/internal/bare-metal/inventory/sync", headers=OPERATOR)
    h = hosts(client)[0]
    for to in ("tenant_ready", "allocated", "sanitising", "burn_in"):
        r = client.post(f"/v1/internal/bare-metal/hosts/{h['id']}/transition", json={"to": to, "reason": "skip ahead"}, headers=OPERATOR)
        assert r.status_code == 409, to
    assert client.post(f"/v1/internal/bare-metal/hosts/{h['id']}/transition", json={"to": "flying", "reason": "x" * 3},
                       headers=OPERATOR).status_code == 422
    with SessionLocal() as db:
        host = db.get(Host, h["id"])
        now = datetime.now(timezone.utc)
        for frm, to in [("allocated", "tenant_ready"), ("failed", "tenant_ready"), ("tenant_ready", "burn_in"),
                        ("sanitising", "allocated"), ("maintenance", "tenant_ready")]:
            host.state = frm
            with pytest.raises(IllegalTransition):
                transition(db, host, to, "test", now)
        host.state, host.needs_sanitisation = "sanitising", True       # no sanitisation report yet
        with pytest.raises(IllegalTransition):
            transition(db, host, "tenant_ready", "test", now)
        host.state = "burn_in"                                          # held tenant data: must go through sanitising
        with pytest.raises(IllegalTransition):
            transition(db, host, "tenant_ready", "test", now)


def test_burn_in_failure_and_serial_mismatch_fail_the_host(client, bm):                           # B.2
    from app.products.baremetal.adapters.validation import get_validation
    inv._instance = inv.MockInventory("H100:2")
    get_validation().fail_burn_in.add("SN-H100-0001")
    lc.get_lifecycle().serials["10.10.0.3"] = "SOMETHING-ELSE"               # second host's controller disagrees
    client.post("/v1/internal/bare-metal/reconcile", headers=OPERATOR)
    states = {h["serial"]: h["state"] for h in hosts(client)}
    assert states == {"SN-H100-0001": "failed", "SN-H100-0002": "failed"}
    r = client.post("/v1/bare-metal", params=q(bm["project"]), json={"name": "x1", "gpu_type": "H100", "nodes": 1}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "insufficient_capacity"
    h = next(h for h in hosts(client) if h["serial"] == "SN-H100-0001")
    burn = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()["burn_in"]
    assert burn and not burn[0]["passed"]


def test_inventory_import_and_coverage(client, bm):                                                # B.1
    client.post("/v1/internal/bare-metal/inventory/sync", headers=OPERATOR)
    assert client.get("/v1/internal/bare-metal/inventory/coverage", headers=OPERATOR).json()["complete"]
    r = client.post("/v1/internal/bare-metal/hosts/import", headers=OPERATOR, json={"hosts": [
        {"name": "spare-01", "serial": "SPARE-1", "rack": "R99", "bmc_address": "10.99.0.1", "gpu_type": "B200"}]})
    assert r.status_code == 201 and r.json()["created"] == 1
    cov = client.get("/v1/internal/bare-metal/inventory/coverage", headers=OPERATOR).json()
    assert not cov["complete"] and [h["serial"] for h in cov["not_in_inventory"]] == ["SPARE-1"]
    assert [h["serial"] for h in hosts(client, gpu_type="B200")] == ["SPARE-1"]
    inv.get_inventory().items.pop()                                          # a host leaves the inventory
    assert client.post("/v1/internal/bare-metal/inventory/sync", headers=OPERATOR).json()["missing"] == 1


# ------------------------------------------------------------------------------------- NetBox (recorded JSON)

def netbox_transport(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers["Authorization"] == "Token test-token"
        path, params = request.url.path, dict(request.url.params)
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": int(path.rstrip("/").split("/")[-1]), **json.loads(request.content)})
        if path == "/api/dcim/racks/":
            return httpx.Response(200, json=json.loads((FIXTURES / "netbox/racks.json").read_text()))
        if path == "/api/dcim/devices/":
            assert params["role"] == "gpu-server"
            page = "devices_page2.json" if params.get("offset") == "2" else "devices_page1.json"
            return httpx.Response(200, json=json.loads((FIXTURES / "netbox" / page).read_text()))
        return httpx.Response(404, json={"detail": "Not found."})
    return httpx.MockTransport(handler)


def test_netbox_client_against_recorded_json(client, bm):                                          # B.1
    seen: list = []
    nb = inv.NetBoxInventory(url="http://netbox.test", token="test-token", role="gpu-server", transport=netbox_transport(seen))
    assert [(r.name, r.site) for r in nb.racks()] == [("R07", "SYD1"), ("R08", "SYD1")]
    devs = nb.devices()                                                       # two pages, following `next`
    assert [(d.serial, d.rack, d.bmc_address, d.gpu_type) for d in devs] == [
        ("NB-H200-0001", "R07", "10.30.0.11", "H200"), ("NB-H200-0002", "R07", "10.30.0.12", "H200"),
        ("NB-B200-0001", "R08", "10.30.0.21", "B200")]                        # B200 from the model name, BMC from a custom field
    # Synchronised with the lifecycle manager: hosts land in the host table and their state is written back.
    inv._instance = nb
    assert client.post("/v1/internal/bare-metal/reconcile", headers=OPERATOR).json()["onboarded"] == {"tenant_ready": 3}
    patches = [json.loads(r.content) for r in seen if r.method == "PATCH" and r.url.path == "/api/dcim/devices/101/"]
    assert [p["custom_fields"]["lifecycle_state"] for p in patches] == ["firmware_baseline", "burn_in", "tenant_ready"]


# ------------------------------------------------------------------------------------- Redfish

def redfish_transport(calls: list):
    data = json.loads((FIXTURES / "redfish/gpu_server.json").read_text())

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append((request.method, path, json.loads(request.content) if request.content else None))
        if request.method == "GET":
            return httpx.Response(200, json=data[path]) if path in data else httpx.Response(404, json={})
        if path.endswith("UpdateService.SimpleUpdate"):                       # the BMC applies the image
            body = json.loads(request.content)
            name = body["ImageURI"].rsplit("/", 1)[-1][:-4]
            component, version = name.split("-", 1)
            data[f"/redfish/v1/UpdateService/FirmwareInventory/{component}"]["Version"] = version
            return httpx.Response(202, json={})
        return httpx.Response(204)
    return httpx.MockTransport(handler)


def test_redfish_client_against_recorded_json():                                                    # B.2, B.6
    calls: list = []
    rf = lc.RedfishLifecycle(transport=redfish_transport(calls), username="", password="")
    d = rf.discover("bmc-01.test")
    assert d["serial"] == "RF-H200-0001" and d["power_state"] == "On" and d["model"] == "HGX-H200-8GPU"
    assert d["firmware"] == {"BIOS": "2.1.0", "BMC": "7.02", "GPU": "96.00.61", "NIC": "28.39.1002"}
    assert rf.apply_firmware("bmc-01.test", FIRMWARE_BASELINE) == FIRMWARE_BASELINE
    updates = [c[2] for c in calls if c[1].endswith("SimpleUpdate")]
    assert len(updates) == 4 and all(u["Targets"] == ["/redfish/v1/Systems/1"] for u in updates)
    steps = {s["step"]: s for s in rf.sanitise("https://bmc-01.test/redfish/v1/Systems/1")}
    assert all(s["ok"] for s in steps.values())
    assert ("POST", "/redfish/v1/Systems/1/Bios/Actions/Bios.ResetBios", {}) in calls
    assert sum(1 for c in calls if c[1].endswith("Drive.SecureErase")) == 2
    assert ("PATCH", "/redfish/v1/Managers/1/NetworkProtocol", {"IPMI": {"ProtocolEnabled": False}}) in calls


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def sushy():
    """sushy-tools' Redfish emulator with its fake driver (no libvirt), on localhost."""
    pytest.importorskip("sushy_tools")
    d = tempfile.mkdtemp()
    conf = os.path.join(d, "emulator.conf")
    with open(conf, "w") as f:
        f.write(f"SUSHY_EMULATOR_FAKE_DRIVER = True\nSUSHY_EMULATOR_LISTEN_IP = '127.0.0.1'\nSUSHY_EMULATOR_STATE_DIR = '{d}'\n"
                "SUSHY_EMULATOR_FAKE_SYSTEMS = [{'uuid': '27946b59-9e44-4fa7-8e91-f3527a1ef094', 'name': 'gpu-node-01', "
                "'power_state': 'Off', 'external_notifier': False, 'nics': [{'mac': '00:5c:52:31:3a:9c', 'ip': '172.22.0.100'}]}]\n")
    port = _free_port()
    proc = subprocess.Popen([sys.executable, "-m", "sushy_tools.emulator.main", "--config", conf, "-p", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(base + "/redfish/v1/", trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            pytest.skip("sushy-tools emulator did not start")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_redfish_client_against_sushy_tools_emulator(sushy):                                       # B.2, B.7
    rf = lc.RedfishLifecycle(username="", password="")
    d = rf.discover(sushy)
    assert d["name"] == "gpu-node-01" and d["power_state"] in ("On", "Off") and d["health"] == "OK"
    assert d["firmware"]["BMC"]                                   # the emulator has no FirmwareInventory: BMC version from the manager
    rf.power(sushy, "On")                                         # ComputerSystem.Reset accepted (applied after a delay)
    rf.set_boot(sushy, "Pxe", once=True)
    system = httpx.get(f"{sushy}/redfish/v1/Systems/27946b59-9e44-4fa7-8e91-f3527a1ef094", trust_env=False).json()
    assert system["Boot"]["BootSourceOverrideTarget"] == "Pxe"
    steps = {s["step"]: s for s in rf.sanitise(f"{sushy}/redfish/v1/Systems/27946b59-9e44-4fa7-8e91-f3527a1ef094")}
    assert steps["boot_wipe_image"]["ok"]
    # The emulator has no BIOS reset or manager network protocol: reported as not done, so such a host would fail
    # sanitisation rather than pass silently.
    assert not steps["bmc_lockdown"]["ok"] and not steps["bios_reset"]["ok"]
    assert not all(s["ok"] for s in steps.values() if s["required"])


def test_partner_lifecycle_adapters_are_not_built():
    for cls in (lc.NotBuiltNICo, lc.NotBuiltBaseCommandManager):
        with pytest.raises(NotImplementedError):
            cls().discover("x")


def test_service_uses_redfish_when_configured(client, bm, sushy):                                  # B.2 end to end on Redfish
    """With the Redfish adapter, a host whose BMC is the emulator is discovered and its firmware read; the baseline
    step fails because the emulator cannot update the BMC, so the host stops in failed rather than going on."""
    lc._instance = lc.RedfishLifecycle(username="", password="")
    inv._instance = inv.MockInventory("")
    inv.get_inventory().items.append(inv.Device("1", "emu-01", "EMU-1", "lab", "R1", sushy, "H200", 8, "HGX-H200-8GPU"))
    client.post("/v1/internal/bare-metal/reconcile", headers=OPERATOR)
    [h] = hosts(client)
    events = client.get(f"/v1/internal/bare-metal/hosts/{h['id']}", headers=OPERATOR).json()["events"]
    assert events[0]["to"] == "firmware_baseline" and h["state"] in ("failed",)
    with SessionLocal() as db:
        assert db.get(Host, h["id"]).firmware.get("BMC")
    assert bm_service.FIRMWARE_BASELINE == FIRMWARE_BASELINE
