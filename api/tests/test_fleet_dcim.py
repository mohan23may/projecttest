"""Fleet: DCIM (B.1, NetBox as the source of truth). Every bare-metal host is placed exactly once, no two devices share
a U, capacity respects feed power, cooling and space, alerts fire on crafted conditions, sync records what changed,
and the NetBox, Prometheus and Redfish clients read the real APIs' shapes (httpx.MockTransport)."""
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select, update

from app import models as core
from app.adapters import dcim as dc, telemetry as tl
from app.db import SessionLocal
from app.products.fleet.tables import DcimPowerFeed

from .conftest import ADMIN
from .fleet_helpers import HOUR, OPERATOR, bare_metal, fleet, q  # noqa: F401


def get(client, path, **params):
    r = client.get(path, params=params, headers=OPERATOR)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def dcim(client, fleet):
    assert client.post("/v1/internal/bare-metal/inventory/sync", headers=OPERATOR).status_code == 200
    return fleet


def all_racks(client):
    return [get(client, f"/v1/internal/dcim/racks/{r['id']}") for r in get(client, "/v1/internal/dcim/racks")["items"]]


def hosts(client):
    return client.get("/v1/internal/bare-metal/hosts", headers=OPERATOR).json()["items"]


def alerts(client, code=None):
    items = get(client, "/v1/internal/dcim/alerts")["items"]
    return [a for a in items if code is None or a["code"] == code]


def location(client, host_id):
    return get(client, f"/v1/internal/bare-metal/hosts/{host_id}")["location"]


def test_every_bare_metal_host_is_placed_exactly_once(client, dcim):
    hs = hosts(client)
    assert len(hs) == 7
    placed = [d["host_id"] for rack in all_racks(client) for d in rack["devices"] if d["host_id"]]
    assert sorted(placed) == sorted(h["id"] for h in hs)
    loc = location(client, hs[0]["id"])
    assert loc["site_id"] == "site-syd1" and loc["rack"] and loc["position"] >= 1 and loc["u_height"] in (8, 10)
    [run] = get(client, "/v1/internal/dcim/sync-runs")["items"]
    assert run["unplaced_hosts"] == []


def test_no_two_devices_share_a_unit_and_everything_fits_the_rack(client, dcim):
    for rack in all_racks(client):
        h = rack["rack"]["u_height"]
        used: dict[int, str] = {}
        for d in rack["devices"]:
            assert 1 <= d["position"] and d["top_u"] <= h, (rack["rack"]["name"], d)
            for u in range(d["position"], d["top_u"] + 1):
                assert u not in used, (rack["rack"]["name"], u, used.get(u), d["id"])
                used[u] = d["id"]
        assert len(rack["units"]) == h and len([u for u in rack["units"] if u["device_id"]]) == len(used)
        assert rack["rack"]["u_used"] == len(used)
        committed = sum(d["max_draw_w"] for d in rack["devices"])
        assert committed <= rack["rack"]["power_capacity_kw"] * 1000 and committed <= rack["rack"]["cooling_kw"] * 1000


def test_capacity_respects_power_cooling_and_space(client, dcim):
    for gpu in ("H200", "B200", "L40S"):
        cap = get(client, "/v1/internal/dcim/capacity", gpu_type=gpu)
        server_w, server_u = cap["server"]["max_power_kw"] * 1000, cap["server"]["u_height"]
        for site in cap["sites"]:
            assert site["servers_fit"] == sum(r["fits"] for r in site["racks"]) and site["gpus_fit"] == 8 * site["servers_fit"]
            for r in site["racks"]:
                assert r["fits"] == min(r["fits_by_power"], r["fits_by_cooling"], r["fits_by_space"])
                assert r["fits"] * server_w <= r["power_free_kw"] * 1000 + 1
                assert r["fits"] * server_w <= r["cooling_free_kw"] * 1000 + 1
                assert r["fits"] * server_u <= sum(r["u_free_runs"])
                assert r[f"fits_by_{r['binding_constraint']}"] == r["fits"]
    h200 = get(client, "/v1/internal/dcim/capacity", gpu_type="H200")
    syd = next(s for s in h200["sites"] if s["site_id"] == "site-syd1")
    assert syd["bare_metal"]["hosts"] == 4 and syd["committed"]["pool_gpus"] > 0
    assert client.get("/v1/internal/dcim/capacity", params={"gpu_type": "Z9"}, headers=OPERATOR).status_code == 422


def test_sites_report_power_and_pue(client, dcim):
    s = get(client, "/v1/internal/dcim/sites")
    assert s["adapter"] == "mock" and s["last_sync"]["summary"]["device"]["total"] > 0
    for site in s["items"]:
        if site["it_power_kw"]:
            assert 1.0 < site["pue"] and site["facility_power_kw"] > site["it_power_kw"]
            assert site["pue"] == round(site["facility_power_kw"] / site["it_power_kw"], 3) or \
                abs(site["pue"] - site["facility_power_kw"] / site["it_power_kw"]) < 0.01
    assert sum(site["gpus"] for site in s["items"]) >= 7 * 8


def test_no_alerts_at_baseline(client, dcim):
    assert alerts(client) == []


def _rack_with_servers(client, dcim):
    a = bare_metal(client, dcim["project"])
    dcim["clock"].t += 2 * HOUR
    host_id = client.get(f"/v1/bare-metal/{a['id']}", params=q(dcim["project"]), headers=ADMIN).json()["hosts"][0]["id"]
    return a, host_id, location(client, host_id)["rack_id"]


def test_inlet_temperature_alerts_against_ashrae(client, dcim):
    _, _, rack = _rack_with_servers(client, dcim)
    r = client.put(f"/v1/dev/fleet/racks/{rack}", json={"inlet_c": 29.0})
    assert r.status_code == 200, r.text
    [a] = alerts(client, "inlet_temperature")
    assert (a["rack_id"], a["severity"], a["value"], a["threshold"]) == (rack, "warning", 29.0, [18.0, 27.0])
    client.put(f"/v1/dev/fleet/racks/{rack}", json={"inlet_c": 34.0})          # outside A1 allowable (15 to 32 C)
    assert alerts(client, "inlet_temperature")[0]["severity"] == "critical"
    client.put(f"/v1/dev/fleet/racks/{rack}", json={"inlet_c": 22.0})
    assert alerts(client, "inlet_temperature") == []


def test_phase_imbalance_alert(client, dcim):
    _, _, rack = _rack_with_servers(client, dcim)
    dc.get_readings().set_rack(rack, phase_skew=0.2)
    found = alerts(client, "pdu_phase_imbalance")
    assert found and {a["rack_id"] for a in found} == {rack} and all(a["value"] > 15 for a in found)
    detail = get(client, f"/v1/internal/dcim/racks/{rack}")
    assert all(len(f["phase_currents_a"]) == 3 for f in detail["feeds"])


def test_rack_power_alert_when_a_feed_is_derated(client, dcim):
    _, _, rack = _rack_with_servers(client, dcim)
    draw_w = get(client, f"/v1/internal/dcim/racks/{rack}")["rack"]["power_draw_kw"] * 1000
    amps = draw_w / (415 * 0.8 * 1.732) / 0.9           # each feed rated so the rack's draw is 90% of it
    with SessionLocal() as db:
        db.execute(update(DcimPowerFeed).where(DcimPowerFeed.rack_id == rack).values(amperage=amps))
        db.commit()
    [a] = alerts(client, "rack_power_high")
    assert a["rack_id"] == rack and a["severity"] == "warning" and 85 < a["value"] < 95
    with SessionLocal() as db:
        db.execute(update(DcimPowerFeed).where(DcimPowerFeed.rack_id == rack).values(amperage=amps * 0.8))
        db.commit()
    assert alerts(client, "rack_power_high")[0]["severity"] == "critical"


def test_gpu_temperature_and_xid_alerts(client, dcim):
    alloc, host_id, rack = _rack_with_servers(client, dcim)
    dcim["telemetry"].set_profile(alloc["id"], sm=0.95, temp_add=25)
    [t] = alerts(client, "gpu_temperature")
    assert t["host_id"] == host_id and t["severity"] == "critical" and t["value"] >= 90
    serial = next(h["serial"] for h in hosts(client) if h["id"] == host_id)
    client.post("/v1/internal/bare-metal/health-events", json={"events": [{"serial": serial, "code": "XID_13"}]}, headers=OPERATOR)
    [x] = alerts(client, "xid_errors")
    assert x["host_id"] == host_id and x["value"] == 1
    device = next(d for d in get(client, f"/v1/internal/dcim/racks/{rack}")["devices"] if d["host_id"] == host_id)
    assert device["health"] == "critical" and device["tenant"]["organisation_id"] == dcim["org_id"]


def test_failed_host_alert(client, dcim):
    _, host_id, _ = _rack_with_servers(client, dcim)
    serial = next(h["serial"] for h in hosts(client) if h["id"] == host_id)
    r = client.post("/v1/internal/bare-metal/health-events", json={"events": [{"serial": serial, "code": "XID_79"}]},
                    headers=OPERATOR)
    assert r.json()["results"][0]["action"] == "drained"
    [f] = alerts(client, "host_failed")
    assert f["host_id"] == host_id and f["severity"] == "critical"
    sev = get(client, "/v1/internal/dcim/alerts", severity="warning")["items"]
    assert all(a["severity"] == "warning" for a in sev)


def test_sync_records_what_changed_and_is_audited(client, dcim):
    first = client.post("/v1/internal/dcim/sync", headers=OPERATOR)
    assert first.status_code == 200, first.text
    again = client.post("/v1/internal/dcim/sync", headers=OPERATOR).json()
    assert all(s["added"] == s["removed"] == s["changed"] == 0 for s in again["summary"].values()) and again["changes"] == []
    r = client.post("/v1/internal/bare-metal/hosts/import", headers=OPERATOR, json={"hosts": [
        {"name": "h200-new-01", "serial": "SN-NEW-0001", "rack": "", "bmc_address": "10.50.0.1", "gpu_type": "H200"}]})
    assert r.status_code == 201, r.text
    run = client.post("/v1/internal/dcim/sync", headers=OPERATOR).json()
    assert run["unplaced_hosts"] == [] and all(c["change"] == "added" for c in run["changes"])
    added = {(c["kind"], c["name"]) for c in run["changes"]}
    assert ("device", "h200-new-01") in added
    servers = [c for c in run["changes"] if c["kind"] == "device" and not c["name"].startswith(("mgmt-", "leaf-"))]
    assert len(servers) == 1                       # the new server, plus a new rack with its switches and feeds if needed
    assert run["summary"]["device"]["added"] == 1 + 2 * run["summary"]["rack"]["added"]
    assert run["summary"]["power_feed"]["added"] == 2 * run["summary"]["rack"]["added"]
    with SessionLocal() as db:
        logs = list(db.scalars(select(core.AuditLog).where(core.AuditLog.action == "dcim.sync")))
    assert len(logs) == 3 and all(entry.organisation_id == "platform" for entry in logs)


def test_sync_failure_is_reported(client, dcim, monkeypatch):
    class Down:
        def snapshot(self, regions, nodes):
            raise httpx.ConnectError("netbox unreachable")
    monkeypatch.setattr(dc, "_instance", Down())
    r = client.post("/v1/internal/dcim/sync", headers=OPERATOR)
    assert r.status_code == 502 and r.json()["error"]["code"] == "dcim_unavailable"


# ------------------------------------------------------------------------------------------- real clients

def _page(results, nxt=None):
    return {"count": len(results), "next": nxt, "previous": None, "results": results}


def test_netbox_dcim_reads_sites_racks_devices_and_feeds():
    """Shapes from the NetBox 4 REST API: brief nested objects, choice fields as {value, label}, `next` paging."""
    base = "https://netbox.example.test"
    racks = [{"id": 11, "name": "syd1-a01", "site": {"id": 1, "name": "Sydney DC1", "slug": "syd1"},
              "location": {"id": 5, "name": "Hall 1"}, "status": {"value": "active", "label": "Active"}, "u_height": 48,
              "custom_fields": {"cooling": "rdhx", "cooling_kw": 50, "row": "B"}},
             {"id": 12, "name": "syd1-a02", "site": {"id": 1, "name": "Sydney DC1", "slug": "syd1"}, "location": None,
              "status": {"value": "planned", "label": "Planned"}, "u_height": 42, "custom_fields": {}}]
    devices = {"11": [{"id": 101, "name": "h200-01", "serial": "SN-H200-0001", "position": 1.0,
                       "face": {"value": "front", "label": "Front"}, "role": {"id": 3, "slug": "gpu-server"},
                       "device_type": {"id": 7, "model": "HGX H200"}, "custom_fields": {"gpu_type": "H200", "gpu_count": 8}},
                      {"id": 102, "name": "leaf-01", "serial": "", "position": 48, "face": {"value": "front"},
                       "role": {"id": 4, "slug": "leaf"}, "device_type": {"id": 8, "model": "Leaf"}, "custom_fields": {}}],
               "12": []}
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Token secret-token"
        url = urlparse(str(request.url))
        qs = parse_qs(url.query)
        seen.append(url.path)
        if url.path == "/api/dcim/sites/":
            return httpx.Response(200, json=_page([{"id": 1, "name": "Sydney DC1", "slug": "syd1",
                                                    "status": {"value": "active"}, "region": {"slug": "nsw"},
                                                    "custom_fields": {"catalogue_region": "au-syd-1"}}]))
        if url.path == "/api/dcim/device-types/":
            return httpx.Response(200, json=_page([{"id": 7, "model": "HGX H200", "u_height": 8.0},
                                                   {"id": 8, "model": "Leaf", "u_height": 1.0}]))
        if url.path == "/api/dcim/power-ports/":
            return httpx.Response(200, json=_page([{"id": 1, "device": {"id": 101}, "maximum_draw": 3000, "allocated_draw": 2550}
                                                   for _ in range(4)] + [{"id": 2, "device": {"id": 102}, "maximum_draw": 750,
                                                                          "allocated_draw": None}]))
        if url.path == "/api/dcim/racks/":
            if qs.get("offset") == ["1"]:
                return httpx.Response(200, json=_page(racks[1:]))
            return httpx.Response(200, json=_page(racks[:1], nxt=f"{base}/api/dcim/racks/?limit=1&offset=1"))
        if url.path == "/api/dcim/devices/":
            return httpx.Response(200, json=_page(devices[qs["rack_id"][0]]))
        if url.path == "/api/dcim/power-panels/":
            return httpx.Response(200, json=_page([{"id": 21, "name": "PP-1"}]))
        if url.path == "/api/dcim/power-feeds/":
            return httpx.Response(200, json=_page([
                {"id": 31, "name": "syd1-a01-A", "power_panel": {"id": 21, "name": "PP-1"}, "rack": {"id": 11},
                 "type": {"value": "primary"}, "voltage": 415, "amperage": 32, "phase": {"value": "three-phase"},
                 "max_utilization": 80},
                {"id": 32, "name": "syd1-a01-B", "power_panel": {"id": 21}, "rack": {"id": 11},
                 "type": {"value": "redundant"}, "voltage": 230, "amperage": 32, "phase": {"value": "single-phase"},
                 "max_utilization": 80},
                {"id": 33, "name": "unracked", "power_panel": {"id": 21}, "rack": None, "voltage": 230, "amperage": 16}]))
        return httpx.Response(404, json={"detail": "Not found."})

    snap = dc.NetBoxDcim(url=base, token="secret-token", transport=httpx.MockTransport(handler)).snapshot([], [])
    assert [(s.id, s.region, s.slug) for s in snap.sites] == [("1", "au-syd-1", "syd1")]
    assert [(r.name, r.room, r.row, r.cooling, r.cooling_kw, r.status, r.u_height) for r in snap.racks] == [
        ("syd1-a01", "Hall 1", "B", "rdhx", 50.0, "active", 48), ("syd1-a02", "", "", "air", 30.0, "planned", 42)]
    gpu, leaf = snap.devices
    assert (gpu.position, gpu.u_height, gpu.role, gpu.gpu_type, gpu.gpu_count, gpu.max_draw_w, gpu.serial) == \
        (1, 8, "gpu-server", "H200", 8, 10200.0, "SN-H200-0001")
    assert (leaf.position, leaf.u_height, leaf.role, leaf.max_draw_w) == (48, 1, "leaf", 750.0)
    a, b = snap.feeds
    assert (a.leg, a.panel, a.phase, a.available_w) == ("A", "PP-1", "three-phase", round(415 * 32 * 0.8 * 1.732))
    assert (b.leg, b.phase, b.available_w) == ("B", "single-phase", round(230 * 32 * 0.8))
    assert seen.count("/api/dcim/racks/") == 2                     # followed the `next` link


def _vector(rows):
    return {"status": "success", "data": {"resultType": "vector", "result": rows}}


def _matrix(values):
    return {"status": "success", "data": {"resultType": "matrix", "result": [{"metric": {}, "values": values}] if values else []}}


def test_prometheus_telemetry_reads_dcgm_series_and_falls_back_to_gr_engine_active():
    h0 = 1_796_637_600                              # an hour boundary
    queries = []
    labels = {"Hostname": "h200-01", "UUID": "GPU-1b2c", "gpu": "0", "modelName": "NVIDIA H200", "namespace": "team-a",
              "pod": "chat-7f9c"}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer prom-token"
        qs = parse_qs(urlparse(str(request.url)).query)
        expr = qs["query"][0]
        queries.append(expr)
        if request.url.path == "/api/v1/query_range":
            assert qs["step"] == ["3600"] and float(qs["start"][0]) == h0 + 3600
            if "DCGM_FI_PROF_SM_ACTIVE" in expr:
                return httpx.Response(200, json=_matrix([]))        # not collected: the 4.x default
            if "DCGM_FI_PROF_GR_ENGINE_ACTIVE" in expr:
                return httpx.Response(200, json=_matrix([[h0 + 3600, "0.42"], [h0 + 7200, "0.5"]]))
            if "DCGM_FI_DEV_GPU_UTIL" in expr:
                return httpx.Response(200, json=_matrix([[h0 + 3600, "71"], [h0 + 7200, "NaN"]]))
            if "FB_USED" in expr:
                return httpx.Response(200, json=_matrix([[h0 + 3600, "0.875"]]))
            if "POWER_USAGE" in expr:
                return httpx.Response(200, json=_matrix([[h0 + 3600, "512.5"]]))
            if "GPU_TEMP" in expr:
                return httpx.Response(200, json=_matrix([[h0 + 3600, "66"]]))
            if "XID" in expr:
                return httpx.Response(200, json=_matrix([[h0 + 7200, "2"]]))
            return httpx.Response(200, json=_matrix([]))
        if expr.startswith("changes("):
            return httpx.Response(200, json=_vector([{"metric": labels, "value": [h0, "1"]}]))
        rows = [("DCGM_FI_DEV_GPU_UTIL", "88"), ("DCGM_FI_PROF_GR_ENGINE_ACTIVE", "0.61"), ("DCGM_FI_PROF_PIPE_TENSOR_ACTIVE", "0.3"),
                ("DCGM_FI_DEV_FB_USED", str(120 * 1024)), ("DCGM_FI_DEV_FB_FREE", str(20 * 1024)),
                ("DCGM_FI_DEV_POWER_USAGE", "590.2"), ("DCGM_FI_DEV_GPU_TEMP", "71")]
        return httpx.Response(200, json=_vector([{"metric": {"__name__": n, **labels}, "value": [h0, v]} for n, v in rows]))

    p = tl.PrometheusTelemetry(url="https://prom.example.test", transport=httpx.MockTransport(handler), scheme="classic",
                               token="prom-token")
    target = tl.GpuTarget("deployment", "dep-1", "H200", 1, selector={"namespace": "team-a", "pod": "chat-.*"})
    s = p.series(target, h0, h0 + 2 * 3600)
    assert sorted(s) == [h0, h0 + 3600]
    first, second = s[h0], s[h0 + 3600]
    assert (first.sm, first.util, first.mem, first.power_w, first.temp_c, first.xid) == (0.42, 0.71, 0.875, 512.5, 66.0, 0)
    assert (second.sm, second.util, second.xid) == (0.5, 0.0, 2)
    assert any('namespace=~"team-a",pod=~"chat-.*"' in e for e in queries)
    [g] = p.gpus(target, h0)
    assert (g.uuid, g.host, g.index, g.util_pct, g.sm_active_pct, g.tensor_active_pct) == ("GPU-1b2c", "h200-01", 0, 88.0, 61.0, 30.0)
    assert (g.mem_used_gb, g.mem_total_gb, g.power_w, g.temp_c, g.xid_errors) == (120.0, 140.0, 590.2, 71.0, 1)
    assert json.dumps(tl.METRICS["units"]).count("_RATIO") == 4    # the unit-suffixed names of the exporter's main branch


def test_prometheus_errors_are_raised():
    def handler(request):
        return httpx.Response(200, json={"status": "error", "errorType": "bad_data", "error": "parse error"})
    p = tl.PrometheusTelemetry(url="https://prom.example.test", transport=httpx.MockTransport(handler), token="")
    with pytest.raises(RuntimeError, match="bad_data"):
        p.query("up", 0)
    with pytest.raises(ValueError):
        tl.selector(tl.GpuTarget("instance", "i-1", "H100", 1))   # nothing to select on


def test_redfish_readings_power_and_inlet():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/redfish/v1/Chassis":
            return httpx.Response(200, json={"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]})
        if path == "/redfish/v1/Chassis/1":
            return httpx.Response(200, json={"@odata.id": path, "Power": {"@odata.id": "/redfish/v1/Chassis/1/Power"},
                                             "Thermal": {"@odata.id": "/redfish/v1/Chassis/1/Thermal"}})
        if path == "/redfish/v1/Chassis/1/Power":
            return httpx.Response(200, json={"PowerControl": [{"MemberId": "0", "PowerConsumedWatts": 6120},
                                                              {"MemberId": "1", "PowerConsumedWatts": None}]})
        if path == "/redfish/v1/Chassis/1/Thermal":
            return httpx.Response(200, json={"Temperatures": [
                {"Name": "CPU1 Temp", "ReadingCelsius": 61, "PhysicalContext": "CPU"},
                {"Name": "Inlet Temp", "ReadingCelsius": 23.5, "PhysicalContext": "Intake"}]})
        return httpx.Response(404)

    r = dc.RedfishReadings(transport=httpx.MockTransport(handler), username="", password="")
    assert r.host("10.10.0.5") == {"power_w": 6120.0, "inlet_c": 23.5}


def test_redfish_falls_back_to_environment_metrics():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/redfish/v1/Chassis":
            return httpx.Response(200, json={"Members": [{"@odata.id": "/redfish/v1/Chassis/GPU_Board"}]})
        if path == "/redfish/v1/Chassis/GPU_Board":
            return httpx.Response(200, json={"EnvironmentMetrics": {"@odata.id": f"{path}/EnvironmentMetrics"}})
        if path.endswith("/EnvironmentMetrics"):
            return httpx.Response(200, json={"PowerWatts": {"Reading": 9800.0}})
        return httpx.Response(404)

    r = dc.RedfishReadings(transport=httpx.MockTransport(handler), username="", password="")
    assert r.host("https://10.10.0.6") == {"power_w": 9800.0, "inlet_c": None}


def test_prometheus_telemetry_reads_dcgm_exporter_4_10_names_by_default():
    """The pinned exporter (4.10.0) publishes unit-suffixed names only; the default scheme must read them, with SM
    active as DCGM_FI_PROF_SM_UTIL_RATIO (enabled in deploy/components/dcgm-exporter/values.yaml)."""
    from app import config
    assert config.DCGM_METRIC_SCHEME == "units"
    h0 = 1_796_637_600
    queries = []
    labels = {"Hostname": "h100-07", "UUID": "GPU-9a", "gpu": "3", "modelName": "NVIDIA H100 80GB HBM3", "namespace": "team-b"}

    def handler(request: httpx.Request) -> httpx.Response:
        qs = parse_qs(urlparse(str(request.url)).query)
        expr = qs["query"][0]
        queries.append(expr)
        if request.url.path == "/api/v1/query_range":
            for name, value in (("DCGM_FI_PROF_SM_UTIL_RATIO", "0.66"), ("DCGM_FI_DEV_GPU_UTIL_RATIO", "0.93"),
                                ("DCGM_FI_PROF_TENSOR_UTIL_RATIO", "0.4"), ("FB_USED_BYTES", "0.5"),
                                ("DCGM_FI_DEV_BOARD_POWER_WATTS", "610"), ("DCGM_FI_DEV_GPU_TEMP_CELSIUS", "70"),
                                ("DCGM_FI_DEV_XID_ERROR", "1")):
                if name in expr:
                    return httpx.Response(200, json=_matrix([[h0 + 3600, value]]))
            return httpx.Response(200, json=_matrix([]))
        if expr.startswith("changes("):
            return httpx.Response(200, json=_vector([]))
        rows = [("DCGM_FI_DEV_GPU_UTIL_RATIO", "0.9"), ("DCGM_FI_PROF_SM_UTIL_RATIO", "0.55"),
                ("DCGM_FI_PROF_TENSOR_UTIL_RATIO", "0.25"), ("DCGM_FI_DEV_FB_USED_BYTES", str(60 * 1024 ** 3)),
                ("DCGM_FI_DEV_FB_FREE_BYTES", str(20 * 1024 ** 3)), ("DCGM_FI_DEV_BOARD_POWER_WATTS", "600"),
                ("DCGM_FI_DEV_GPU_TEMP_CELSIUS", "68")]
        return httpx.Response(200, json=_vector([{"metric": {"__name__": n, **labels}, "value": [h0, v]} for n, v in rows]))

    p = tl.PrometheusTelemetry(url="https://prom.example.test", transport=httpx.MockTransport(handler), token="")
    target = tl.GpuTarget("deployment", "dep-2", "H100", 1, selector={"namespace": "team-b"})
    [(hour, point)] = p.series(target, h0, h0 + 3600).items()
    assert (point.sm, point.util, point.tensor, point.mem, point.power_w, point.temp_c, point.xid) == (0.66, 0.93, 0.4, 0.5, 610.0, 70.0, 1)
    assert not any("DCGM_FI_PROF_SM_ACTIVE" in e or "DCGM_FI_DEV_GPU_UTIL{" in e for e in queries)   # no classic names
    [g] = p.gpus(target, h0)
    assert (g.util_pct, g.sm_active_pct, g.mem_used_gb, g.mem_total_gb, g.power_w) == (90.0, 55.0, 60.0, 80.0, 600.0)
