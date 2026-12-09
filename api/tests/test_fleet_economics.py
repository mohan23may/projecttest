"""Fleet: token economics per GPU-hour (section 14.6, A1.23, P2) and the operator fleet view. The API's arithmetic
equals perf/economics for the same inputs, the section 14.6 table is exact, and fleet totals equal the sum over
tenants."""
import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from app import config
from app.products.fleet import economics as eco

from .conftest import ADMIN, DEV
from .fleet_helpers import HOUR, OPERATOR, bare_metal, chat, cluster, endpoint, fleet, instance, key, q, rival  # noqa: F401

PERF = Path(__file__).resolve().parents[2] / "perf" / "economics"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"perf_{name}", PERF / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                   # dataclasses look their module up while the class is built
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def traffic(client, fleet):
    """A dedicated endpoint and the serverless llama pool both serving Harbour Bank for 24 hours."""
    p, c = fleet["project"], fleet["clock"]
    cluster(client, p)                             # dedicated endpoints run on a cluster attached to the project
    ep = endpoint(client, p)
    assert client.post("/v1/inference/serverless/signup", params=q(p), json={"accept_terms": True},
                       headers=ADMIN).status_code == 201
    k = key(client, p)
    usage = {"dedicated": [], "serverless": []}
    for h in range(24):
        c.t += HOUR
        usage["dedicated"].append(chat(client, k, ep["model"], f"Question {h}: what is my balance?")["usage"])
        if h % 2 == 0:
            usage["serverless"].append(chat(client, k, "llama-3.1-8b-instruct", f"Summarise statement {h}")["usage"])
    return {"endpoint": ep, "usage": usage}


def test_too_little_traffic_is_not_compared(client, fleet, traffic):
    """A dedicated GPU that served a few hundred tokens would read as a huge cost per million: the row says there is
    too little traffic to compare and names no cheaper option. The figure stays in the row for a tooltip."""
    from app.products.fleet import views
    rows = {x["kind"]: x for x in client.get("/v1/utilisation/tokens", params=q(fleet["project"]), headers=ADMIN).json()["items"]}
    d = rows["dedicated"]
    assert d["output_tokens"] < views.MIN_COMPARE_OUTPUT_TOKENS == d["min_output_tokens"]
    assert d["comparable"] is False and d["cheaper"] is None and d["cost_per_million_tokens"] is not None


def test_tokens_per_deployment_and_serverless_model(client, fleet, traffic, monkeypatch):
    from app.products.fleet import views
    monkeypatch.setattr(views, "MIN_COMPARE_OUTPUT_TOKENS", 1)       # compare even this small amount of traffic
    r = client.get("/v1/utilisation/tokens", params=q(fleet["project"]), headers=ADMIN)
    assert r.status_code == 200, r.text
    rows = {x["kind"]: x for x in r.json()["items"]}
    d, s = rows["dedicated"], rows["serverless"]
    out = sum(u["completion_tokens"] for u in traffic["usage"]["dedicated"])
    assert d["id"] == traffic["endpoint"]["id"] and d["output_tokens"] == out and d["requests"] == 24
    assert d["tokens_per_gpu_hour"] == round(out / d["gpu_hours"]) or abs(d["tokens_per_gpu_hour"] - out / d["gpu_hours"]) < 1
    assert Decimal(d["cost_per_million_tokens"]) == (Decimal(d["cost"]) / out * 1_000_000).quantize(Decimal("0.01")) or \
        abs(Decimal(d["cost_per_million_tokens"]) - Decimal(d["cost"]) / out * 1_000_000) < Decimal("0.02")
    assert d["serverless_model"] == "llama-3.1-8b-instruct" and d["cheaper"] == "serverless" and d["comparable"] is True
    assert Decimal(d["serverless_cost_same_tokens"]) < Decimal(d["cost"])
    su = traffic["usage"]["serverless"]
    assert s["name"] == "llama-3.1-8b-instruct" and s["requests"] == 12
    assert s["output_tokens"] == sum(u["completion_tokens"] for u in su)
    expected = (Decimal(s["input_tokens"]) * Decimal("0.10") + Decimal(s["cached_tokens"]) * Decimal("0.10") * Decimal("0.5")
                + Decimal(s["output_tokens"]) * Decimal("0.20")) / 1_000_000
    assert abs(Decimal(s["cost"]) - expected) <= Decimal("0.000002") and Decimal(s["cost"]) > 0
    assert s["gpu_hours"] is not None and s["gpu_type"] == "H100"     # its share of the shared pool


def test_section_14_6_scenarios_are_exact_and_equal_the_perf_script(client):
    r = client.get("/v1/internal/fleet/token-economics", headers=OPERATOR)
    assert r.status_code == 200, r.text
    cases = r.json()["scenarios"]["cases"]
    assert [c["tokens_per_gpu_hour"] for c in cases] == pytest.approx([3_150_000, 6_300_000, 7_560_000, 9_450_000], abs=1e-6)
    assert [round(c["revenue_per_gpu_hour"], 2) for c in cases] == [1.89, 3.78, 4.54, 5.67]
    perf = _load("gpu_hour_report")
    assert cases == perf.scenarios()
    alt = client.get("/v1/internal/fleet/token-economics", params={"tps": 3000, "price": 0.45}, headers=OPERATOR).json()
    assert alt["scenarios"]["cases"] == perf.scenarios(3000, 0.45)


def test_p2_cost_per_million_tokens_equals_the_perf_script():
    perf = _load("cost_per_mtok")
    for cost, tps in ((2.10, 2500), (2.60, 1800.5), (3.90, 4200), (0.90, 600)):
        got = eco.p2_costs(cost, tps)
        assert list(got) == ["35%", "50%", "70%"]
        for u in perf.DEFAULT_UTILISATION:
            assert got[f"{u:.0%}"] == round(perf.cost_per_million_tokens(cost, tps, u), 4)
            assert eco.tokens_per_gpu_hour(tps, u) == perf.tokens_per_gpu_hour(tps, u)
    assert eco.p2_costs(2.10, 0) is None
    with pytest.raises(ValueError):
        eco.cost_per_million_tokens(2.10, 2500, 0)


def test_token_economics_rows(client, fleet, traffic):
    e = client.get("/v1/internal/fleet/token-economics", headers=OPERATOR).json()
    assert e["assumptions"]["p2_utilisation"] == [0.35, 0.5, 0.7]
    products = {(x["product"], x["gpu_type"]) for x in e["pools"]}
    assert ("dedicated", "H200") in products and ("serverless", "H100") in products
    for row in e["pools"] + e["models"]:
        if row["revenue_per_gpu_hour"] is not None:
            assert row["decision"] == eco.better_use(row["revenue_per_gpu_hour"], row["rental_price_per_gpu_hour"])
        assert row["gpu_hours_serving"] <= row["gpu_hours_available"] + 1e-6
        cost = eco.gpu_costs()[row["gpu_type"]]
        p2 = row["cost_per_million_tokens"]
        assert row["throughput_basis"] == "planning_estimate"      # a few hundred tokens are not a measurement
        assert p2["35%"] > p2["50%"] > p2["70%"] and p2 == eco.p2_costs(cost, _planning_tps(row["gpu_type"]))
    [ded] = [m for m in e["models"] if m["product"] == "dedicated"]
    assert ded["model"] == "llama-3.1-8b-instruct"
    assert ded["output_tokens"] == sum(u["completion_tokens"] for u in traffic["usage"]["dedicated"])
    assert ded["revenue_basis"] == "per_gpu_hour" and ded["rental_price_sku"] == "gpu.H200.instance"
    sl = [m for m in e["models"] if m["product"] == "serverless" and m["model"] == "llama-3.1-8b-instruct"]
    assert sl and sl[0]["revenue_basis"] == "per_token" and Decimal(sl[0]["token_revenue"]) > 0


def _planning_tps(gpu_type):
    from app.products.deploy.planner import replica_tokens_per_second
    return replica_tokens_per_second(8.0, gpu_type, 1)


def test_measured_throughput_drives_p2_once_there_are_enough_tokens(client, fleet, traffic, monkeypatch):
    from app.products.fleet import views
    monkeypatch.setattr(views, "MIN_MEASURED_OUTPUT_TOKENS", 1)
    e = client.get("/v1/internal/fleet/token-economics", headers=OPERATOR).json()
    [ded] = [m for m in e["models"] if m["product"] == "dedicated"]
    assert ded["throughput_basis"] == "measured"
    tps = ded["output_tokens"] / (ded["gpu_hours_serving"] * 3600)
    assert abs(ded["tokens_per_sec_per_gpu"] - tps) / tps < 0.05
    expected = eco.p2_costs(eco.gpu_costs()["H200"], tps)
    for u in ("35%", "50%", "70%"):
        assert abs(ded["cost_per_million_tokens"][u] - expected[u]) / expected[u] < 0.05


def test_operator_key_required_on_every_internal_route(client, fleet):
    for path in ("/v1/internal/fleet/utilisation", "/v1/internal/fleet/token-economics",
                 f"/v1/internal/fleet/tenants/{fleet['org_id']}/utilisation", "/v1/internal/dcim/sites",
                 "/v1/internal/dcim/racks", "/v1/internal/dcim/racks/x", "/v1/internal/dcim/capacity",
                 "/v1/internal/dcim/alerts", "/v1/internal/dcim/sync-runs"):
        for headers in ({}, ADMIN, DEV, {"X-Operator-Key": "wrong"}):
            assert client.get(path, headers=headers).status_code == 403, (path, headers)
    assert client.post("/v1/internal/dcim/sync", headers=ADMIN).status_code == 403


def test_fleet_totals_equal_the_sum_over_tenants(client, fleet, traffic):
    p, c = fleet["project"], fleet["clock"]
    bare_metal(client, p)
    instance(client, p)
    other = rival(client)
    k = key(client, other["project"], headers=other["headers"])
    assert client.post("/v1/inference/serverless/signup", params=q(other["project"]), json={"accept_terms": True},
                       headers=other["headers"]).status_code == 201
    instance(client, other["project"], name="rival-vm", headers=other["headers"])
    for _ in range(10):
        c.t += HOUR
        chat(client, k, "llama-3.1-8b-instruct")
    f = client.get("/v1/internal/fleet/utilisation", headers=OPERATOR).json()
    tenants = {t["organisation_id"]: t for t in f["by_tenant"]}
    assert {fleet["org_id"], other["org"]["id"], None} <= set(tenants)
    assert abs(f["gpu_hours_allocated"] - sum(t["gpu_hours_allocated"] for t in f["by_tenant"])) < 0.05
    assert abs(f["gpu_hours_busy"] - sum(t["gpu_hours_busy"] for t in f["by_tenant"])) < 0.05
    assert abs(f["gpu_hours_allocated"] - sum(x["gpu_hours_allocated"] for x in f["by_product"] if x["product"] != "unallocated")) < 0.5
    assert abs(sum(x["gpus"] for x in f["by_product"]) - f["gpus_total"]) < 0.05
    assert sum(x["gpus_total"] for x in f["by_pool"]) == f["gpus_total"]
    assert abs(f["gpu_hours_allocated"] - sum(d["gpu_hours_allocated"] for d in f["by_day"])) < 0.5
    harbour = client.get("/v1/utilisation", params=q(p), headers=ADMIN).json()["totals"]
    assert abs(tenants[fleet["org_id"]]["gpu_hours_allocated"] - harbour["gpu_hours_allocated"]) < 0.05
    assert tenants[None]["organisation"].startswith("Platform")
    assert f["targets"] == {"allocation_pct": 85.0, "utilisation_pct": 70.0}
    h200 = client.get("/v1/internal/fleet/utilisation", params={"gpu_type": "H200"}, headers=OPERATOR).json()
    assert {x["gpu_type"] for x in h200["by_pool"]} == {"H200"} and h200["gpus_total"] < f["gpus_total"]


def test_targets_are_configurable(client, monkeypatch):
    monkeypatch.setattr(config, "FLEET_TARGET_ALLOCATION_PCT", 90.0)
    monkeypatch.setattr(config, "FLEET_TARGET_UTILISATION_PCT", 60.0)
    f = client.get("/v1/internal/fleet/utilisation", headers=OPERATOR).json()
    assert f["targets"] == {"allocation_pct": 90.0, "utilisation_pct": 60.0}
