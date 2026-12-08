"""Fleet: customer GPU utilisation (A1.23, F.6). Totals add up across resources and days, recommendations fire for the
right cases, the per-GPU detail works, permissions narrow the view, and no tenant sees another's numbers."""
from decimal import Decimal

import pytest

from .conftest import ADMIN, APP, DEV, OTHER
from .fleet_helpers import (HOUR, OPERATOR, bare_metal, by_kind, chat, cluster, endpoint, fleet, instance, key, q,  # noqa: F401
                            rival, utilisation)


def _close(a, b, tol=0.05):
    assert abs(a - b) <= tol, (a, b)


def _run(c, hours, every=None, fn=None):
    for h in range(hours):
        c.t += HOUR
        if every and h % every == 0:
            fn()


def _host_serial(client, project, alloc_id):
    r = client.get(f"/v1/bare-metal/{alloc_id}", params=q(project), headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["hosts"][0]["serial"]


@pytest.fixture()
def busy_project(client, fleet):
    """Bare metal, a Kubernetes cluster, a fractional instance and a dedicated endpoint, held for 30 hours."""
    p, c = fleet["project"], fleet["clock"]
    out = {"bm": bare_metal(client, p), "cluster": cluster(client, p), "instance": instance(client, p),
           "endpoint": endpoint(client, p)}
    k = key(client, p)
    _run(c, 30, 3, lambda: chat(client, k, out["endpoint"]["model"]))
    return out


def test_totals_add_up_across_resources_and_days(client, fleet, busy_project):
    u = utilisation(client, fleet["project"])
    t = u["totals"]
    counted = [r for r in u["resources"] if r["in_totals"]]
    assert {r["kind"] for r in counted} >= {"bare_metal", "cluster", "instance", "deployment"}
    _close(t["gpu_hours_allocated"], sum(r["gpu_hours_allocated"] for r in counted))
    _close(t["gpu_hours_busy"], sum(r["gpu_hours_busy"] for r in counted))
    _close(t["gpu_hours_allocated"], sum(d["gpu_hours_allocated"] for d in u["by_day"]))
    _close(t["gpu_hours_busy"], sum(d["gpu_hours_busy"] for d in u["by_day"]))
    assert Decimal(t["cost"]) == sum(Decimal(r["cost"]) for r in u["resources"])
    assert Decimal(t["idle_cost"]) == sum(Decimal(r["idle_cost"]) for r in u["resources"])
    for r in u["resources"]:
        assert 0 <= r["gpu_hours_busy"] <= r["gpu_hours_allocated"] + 1e-6
        assert 0 <= r["utilisation_pct"] <= 100 and Decimal(r["idle_cost"]) <= Decimal(r["cost"])
        assert r["telemetry_coverage_pct"] == 100.0                     # the mock reports every hour
        assert r["gpu_util_pct"] >= r["sm_active_pct"]                   # GPU_UTIL overstates; busy is SM active
    [bm] = by_kind(u, "bare_metal")
    assert bm["gpus"] == 8 and bm["gpu_hours_allocated"] == 240.0       # one 8-GPU server for 30 hours
    assert t["utilisation_pct"] == round(100 * t["gpu_hours_busy"] / t["gpu_hours_allocated"], 1) or \
        abs(t["utilisation_pct"] - 100 * t["gpu_hours_busy"] / t["gpu_hours_allocated"]) < 0.1
    assert u["thresholds"]["low_utilisation_pct"] == 20 and len(u["by_day"]) >= 2


def test_a_one_day_window_counts_only_that_day(client, fleet, busy_project):
    week, day = utilisation(client, fleet["project"], days=7), utilisation(client, fleet["project"], days=1)
    assert 0 < day["totals"]["gpu_hours_allocated"] < week["totals"]["gpu_hours_allocated"]
    [bm] = by_kind(day, "bare_metal")
    assert bm["gpu_hours_allocated"] == 8 * 24.0


def test_recommendations_fire_for_the_right_cases(client, fleet):
    p, c, tel = fleet["project"], fleet["clock"], fleet["telemetry"]
    idle_bm = bare_metal(client, p, name="idle")
    hot = cluster(client, p, name="hot")
    tight = instance(client, p, name="tight")
    llama = endpoint(client, p, name="chat")
    small = endpoint(client, p, name="tiny", model="qwen2.5-0.5b-instruct", gpu_type="H100")
    tel.set_profile(idle_bm["id"], sm=0.01)
    tel.set_profile(hot["id"], sm=0.95)
    tel.set_profile(tight["id"], mem=0.95)
    k = key(client, p)
    _run(c, 12, 4, lambda: chat(client, k, llama["model"]))
    recs = {r["id"]: r["recommendation"] for r in utilisation(client, p)["resources"]}
    assert recs[idle_bm["id"]]["code"] == "release"
    assert recs[hot["id"]]["code"] == "scale_out"
    assert recs[tight["id"]]["code"] == "larger_gpu" and "141 GB" in recs[tight["id"]]["message"]
    move = recs[llama["id"]]
    assert move["code"] == "move_to_serverless" and Decimal(move["serverless_cost"]) < Decimal(move["dedicated_cost"])
    assert move["link"]["path"] == "/v1/inference/serverless/models"
    assert recs[small["id"]]["code"] == "scale_to_zero"                 # no serverless pool serves these weights


def test_rightsize_between_release_and_low_thresholds(client, fleet):
    p, c, tel = fleet["project"], fleet["clock"], fleet["telemetry"]
    i = instance(client, p)
    tel.set_profile(i["id"], sm=0.10)
    _run(c, 8)
    [r] = [x for x in utilisation(client, p)["resources"] if x["id"] == i["id"]]
    assert 5 <= r["utilisation_pct"] < 20 and r["recommendation"]["code"] == "rightsize"


def test_no_recommendation_before_six_hours_held(client, fleet):
    p, c, tel = fleet["project"], fleet["clock"], fleet["telemetry"]
    i = instance(client, p)
    tel.set_profile(i["id"], sm=0.01)
    _run(c, 3)
    [r] = [x for x in utilisation(client, p)["resources"] if x["id"] == i["id"]]
    assert r["recommendation"] is None


def test_xid_errors_recommend_a_health_check(client, fleet):
    p, c = fleet["project"], fleet["clock"]
    a = bare_metal(client, p)
    _run(c, 8)
    serial = _host_serial(client, p, a["id"])
    r = client.post("/v1/internal/bare-metal/health-events", json={"events": [{"serial": serial, "code": "XID_13", "gpu_index": 2}]},
                    headers=OPERATOR)
    assert r.status_code == 200 and r.json()["results"][0]["action"] == "recorded"
    [bm] = by_kind(utilisation(client, p), "bare_metal")
    assert bm["xid_errors"] == 1
    assert bm["recommendation"]["code"] == "health_check" and bm["recommendation"]["severity"] == "critical"
    assert bm["recommendation"]["link"]["path"] == "/v1/bare-metal/tickets"


def test_resource_detail_has_every_gpu_and_an_hourly_series(client, fleet, busy_project):
    p = fleet["project"]
    a = busy_project["bm"]
    r = client.get(f"/v1/utilisation/resources/bare_metal/{a['id']}", params=q(p), headers=ADMIN)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["resource"]["id"] == a["id"] and len(d["gpus"]) == 8
    assert len({g["uuid"] for g in d["gpus"]}) == 8 and all(g["uuid"].startswith("GPU-") for g in d["gpus"])
    assert all(0 < g["mem_total_gb"] <= 141 for g in d["gpus"])
    assert len(d["series"]) == 30
    assert {"ts", "util_pct", "sm_active_pct", "tensor_active_pct", "memory_used_pct", "power_w", "temp_c", "xid_errors"} \
        == set(d["series"][0])
    assert d["hosts"] and d["hosts"][0]["gpu_indices"] == list(range(8))
    ep = busy_project["endpoint"]
    r = client.get(f"/v1/utilisation/resources/deployment/{ep['id']}", params=q(p), headers=ADMIN)
    assert r.status_code == 200 and r.json()["gpus"]
    assert client.get("/v1/utilisation/resources/robot/x", params=q(p), headers=ADMIN).status_code == 422
    assert client.get("/v1/utilisation/resources/bare_metal/nope", params=q(p), headers=ADMIN).status_code == 404


def test_a_caller_sees_only_the_kinds_of_services_they_can_read(client, fleet, busy_project):
    p = fleet["project"]
    app = utilisation(client, p, headers=APP)                           # inference_user on inference only
    assert {r["kind"] for r in app["resources"]} == {"deployment"}
    bm = busy_project["bm"]
    assert client.get(f"/v1/utilisation/resources/bare_metal/{bm['id']}", params=q(p), headers=APP).status_code == 404
    dev = utilisation(client, p, headers=DEV)
    assert {"bare_metal", "cluster", "instance", "deployment"} <= {r["kind"] for r in dev["resources"]}


def test_tenant_isolation_on_every_customer_route(client, fleet, busy_project):
    p = fleet["project"]
    bm = busy_project["bm"]
    for path in ("/v1/utilisation", "/v1/utilisation/tokens", f"/v1/utilisation/resources/bare_metal/{bm['id']}"):
        assert client.get(path, params=q(p), headers=OTHER).status_code == 404, path
    other = rival(client)
    rp, rh = other["project"], other["headers"]
    assert client.get(f"/v1/utilisation/resources/bare_metal/{bm['id']}", params=q(rp), headers=rh).status_code == 404
    mine = client.get("/v1/utilisation", params=q(rp), headers=rh).json()
    assert mine["resources"] == [] and mine["totals"]["gpu_hours_allocated"] == 0
    assert client.get("/v1/utilisation/tokens", params=q(rp), headers=rh).json()["items"] == []
    for path in ("/v1/utilisation", "/v1/utilisation/tokens"):
        assert client.get(path, params=q(p), headers=rh).status_code == 404


def test_operator_tenant_view_matches_the_customer_view(client, fleet, busy_project):
    org = fleet["org_id"]
    assert client.get(f"/v1/internal/fleet/tenants/{org}/utilisation").status_code == 403
    r = client.get(f"/v1/internal/fleet/tenants/{org}/utilisation", headers=OPERATOR)
    assert r.status_code == 200
    customer = utilisation(client, fleet["project"])
    assert r.json()["totals"]["gpu_hours_allocated"] == customer["totals"]["gpu_hours_allocated"]
    assert client.get("/v1/internal/fleet/tenants/nope/utilisation", headers=OPERATOR).status_code == 404
