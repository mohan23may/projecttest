"""Phase 5a: usage ledger, billing sync and rate cards; bare metal (SPEC.md 16.2, 16.6, 16.9 and 17.2).

Acceptance tests 18, 21 and 22 are here, the phase's "done when" (one project shows node, GPU and token usage with
amounts), and tenant isolation (test 1) for bare-metal allocations, the ledger and the rate card.
"""
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app import models
from app.adapters import billing as bl, metering as mt, orchestration as orc
from app.adapters.metering import UsageLine, UsageReport
from app.db import SessionLocal

from .conftest import ADMIN, APP, DEV, OTHER
from .test_usage import OPERATOR, base_version, by, chat, clock, q, rival_org, window  # noqa: F401  (fixtures)

WINDOW = {"from": "2026-11-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"}


def collect(client):
    r = client.post("/v1/internal/usage/collect", json=WINDOW, headers=OPERATOR)
    assert r.status_code == 200, r.text
    return r.json()


def count(table) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(table))


@pytest.fixture()
def bm_project(client, clock):
    """Harbour Bank entitled to bare metal; a project with bare metal, inference and serverless, and a 24-GPU quota."""
    orc.get_orchestration().clock = clock
    harbour = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    services = ["bare_metal", "k8s", "slurm", "gpu_instances", "jobs", "models", "inference", "serverless"]
    assert client.put(f"/v1/internal/organisations/{harbour}/entitlements", json={"services": services}, headers=OPERATOR).status_code == 200
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    cluster = client.get("/v1/clusters", headers=ADMIN).json()[0]
    p = client.post("/v1/projects", headers=ADMIN, json={
        "name": "metal", "cluster_id": cluster["id"], "gpu_quota": 24, "services": ["bare_metal", "models", "inference", "serverless"],
        "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
                   {"principal_type": "group", "principal_id": groups["Applications"], "role": "inference_user",
                    "services": ["inference", "serverless"]}]})
    assert p.status_code == 201, p.text
    return p.json()


def test_replaying_an_event_gives_one_rated_row(client, project, clock):                     # test 18
    """The metering feed repeats an event, and the collector runs twice: one ledger row and one rated row."""
    line = UsageLine(project["organisation_id"] if "organisation_id" in project else
                     client.get("/v1/organisation", headers=ADMIN).json()["id"], project["id"], "inference", "ep-1",
                     "gpu_seconds", 3600.0, "GPU-seconds", "gpu.H200.serving",
                     datetime(2026, 12, 7, tzinfo=timezone.utc), datetime(2026, 12, 8, tzinfo=timezone.utc), event_id="evt-42")

    class Repeating:
        quantity = 3600.0

        def compute_usage(self, org_id, start, end):
            l = UsageLine(**{**line.__dict__, "quantity": self.quantity})
            return UsageReport([l, l] if org_id == line.organisation_id else [], end)   # the same event twice

        def token_usage(self, org_id, start, end):
            return UsageReport([], end)

    feed = mt._instance = Repeating()
    first = collect(client)
    collect(client)
    assert first["usage"][line.organisation_id] == {"events": 1, "created": 1, "updated": 0}
    assert first["rated"][line.organisation_id]["created"] == 1
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(models.UsageEvent).where(models.UsageEvent.event_id == "evt-42")) == 1
        assert db.scalar(select(func.count()).select_from(models.RatedUsage).where(models.RatedUsage.event_id == "evt-42")) == 1
    feed.quantity = 7200.0                                         # a correction to the same event replaces it
    again = collect(client)
    assert again["usage"][line.organisation_id]["updated"] == 1
    with SessionLocal() as db:
        row = db.get(models.RatedUsage, "evt-42")
        assert Decimal(row.amount) == Decimal("7.000000")
        assert db.scalar(select(func.count()).select_from(models.RatedUsage).where(models.RatedUsage.event_id == "evt-42")) == 1


def test_bare_metal_is_metered_on_allocation_time(client, bm_project, clock):                 # test 21
    """Node-seconds come from the allocation lifecycle alone: no serving, gateway or GPU metrics are involved."""
    a = client.post("/v1/bare-metal", params=q(bm_project), json={"name": "trainer", "gpu_type": "H200", "nodes": 2}, headers=DEV)
    assert a.status_code == 201, a.text
    assert a.json()["gpus"] == 16 and a.json()["status"] == "allocated"
    calls = [c[0] for c in orc.get_orchestration().calls]
    assert "allocate_bare_metal" in calls
    clock.t += 3 * 3600
    collect(client)
    lines = client.get("/v1/usage", params=q(bm_project, **window()), headers=DEV).json()["lines"]
    node = by(lines, meter="node_seconds")
    assert len(node) == 1 and node[0]["resource_name"] == "trainer" and node[0]["service_key"] == "bare_metal"
    assert node[0]["sku"] == "node.H200.bare_metal" and node[0]["unit"] == "node-seconds"
    assert node[0]["quantity"] == 2 * 3 * 3600 and node[0]["amount"] == pytest.approx(2 * 3 * 26.00)
    assert not by(lines, meter="gpu_seconds")                      # nothing about GPUs is read for bare metal


def test_released_bare_metal_stops_accruing(client, bm_project, clock):
    orc.get_orchestration().clock = clock
    a = client.post("/v1/bare-metal", params=q(bm_project), json={"name": "short", "gpu_type": "H100", "nodes": 1}, headers=DEV).json()
    clock.t += 3600
    r = client.delete(f"/v1/bare-metal/{a['id']}", params=q(bm_project), headers=DEV)
    assert r.status_code == 200 and r.json()["status"] == "released"
    clock.t += 5 * 3600
    collect(client)
    node = by(client.get("/v1/usage", params=q(bm_project, **window()), headers=DEV).json()["lines"], meter="node_seconds")
    assert [l["quantity"] for l in node] == [3600] and node[0]["amount"] == pytest.approx(19.0)   # 1 node-hour of H100
    again = client.post("/v1/bare-metal", params=q(bm_project), json={"name": "again", "gpu_type": "H100", "nodes": 3}, headers=DEV)
    assert again.status_code == 201                                # the released nodes no longer count against quota


def test_one_project_shows_node_gpu_and_token_usage_with_amounts(client, bm_project, clock):  # phase 5a "done when"
    orc.get_orchestration().clock = clock
    client.post("/v1/bare-metal", params=q(bm_project), json={"name": "box", "gpu_type": "H200", "nodes": 1}, headers=DEV)
    ep = client.post("/v1/endpoints", params=q(bm_project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(bm_project), json={"model_version_id": base_version(client, bm_project)},
                headers=DEV)
    sl = client.post("/v1/endpoints", params=q(bm_project), json={"name": "shared", "type": "serverless"}, headers=DEV).json()
    client.post(f"/v1/endpoints/{sl['id']}/deploy", params=q(bm_project), json={"model_version_id": base_version(client, bm_project)},
                headers=DEV)
    chat(client, bm_project, sl["id"], " ".join(["word"] * 1000))
    clock.t += 3600
    collect(client)
    rep = client.get("/v1/usage", params=q(bm_project, **window()), headers=DEV).json()
    meters = {l["meter"] for l in rep["lines"]}
    assert {"node_seconds", "gpu_seconds", "input_tokens", "output_tokens"} <= meters
    assert all(l["rating"] == "rated" and l["amount"] is not None for l in rep["lines"])
    t = rep["totals"]
    assert t["node_hours"] == 1.0 and t["serving_gpu_hours"] == 1.0 and t["tokens"] > 1000 and t["pending_lines"] == 0
    expected = 26.00 + 3.50 + 1000 * 0.20 / 1e6                   # node-hour, GPU-hour, serverless input (mock prices)
    assert t["amount"] == pytest.approx(expected + by(rep["lines"], meter="output_tokens")[0]["amount"], abs=1e-6)
    assert rep["data_as_of"] and rep["amounts_as_of"]


def test_unrated_usage_shows_as_pending(client, project, clock):
    """Usage the billing platform has not rated yet is shown, without an amount, until the next sync."""
    client.post("/v1/endpoints", params=q(project), json={"name": "waiting", "gpu_type": "H200"}, headers=DEV)
    clock.t += 3600
    real = bl.get_billing().rated_lines
    bl.get_billing().rated_lines = lambda org_id, start, end: []
    try:
        collect(client)
    finally:
        bl.get_billing().rated_lines = real
    rep = client.get("/v1/usage", params=q(project, **window()), headers=DEV).json()
    line = by(rep["lines"], resource_name="waiting")[0]
    assert line["rating"] == "pending" and line["amount"] is None and rep["totals"]["pending_lines"] == 1
    collect(client)
    line = by(client.get("/v1/usage", params=q(project, **window()), headers=DEV).json()["lines"], resource_name="waiting")[0]
    assert line["rating"] == "rated" and line["amount"] == pytest.approx(3.5)


def test_synced_contract_price_for_one_organisation_only(client, project, clock):            # test 22
    harbour = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    bl.get_billing().set_contract_price(harbour, "gpu.H200.serving", Decimal("2.00"))
    org, p, who = rival_org(client)
    collect(client)
    with SessionLocal() as db:
        contract = list(db.scalars(select(models.PriceCache).where(models.PriceCache.organisation_id.is_not(None))))
        assert [(c.organisation_id, c.sku, c.unit_price) for c in contract] == [(harbour, "gpu.H200.serving", "2.00")]
    mine = {x["sku"]: x for x in client.get("/v1/prices", headers=DEV).json()["prices"]}
    theirs = {x["sku"]: x for x in client.get("/v1/prices", headers=who).json()["prices"]}
    assert (mine["gpu.H200.serving"]["unit_price"], mine["gpu.H200.serving"]["contract_price"]) == (2.0, True)
    assert (theirs["gpu.H200.serving"]["unit_price"], theirs["gpu.H200.serving"]["contract_price"]) == (3.5, False)
    assert mine["node.H200.bare_metal"]["pricing_unit"] == "node-hour"


def test_rate_card_for_contract_customers_is_empty(client, clock):
    org, p, who = rival_org(client, billing_mode="contract", name="Bigco")
    collect(client)
    r = client.get("/v1/prices", headers=who).json()
    assert r["billing_mode"] == "contract" and r["prices"] == []


def test_bare_metal_access_and_quota(client, bm_project, project, clock):
    big = client.post("/v1/bare-metal", params=q(bm_project), json={"name": "huge", "gpu_type": "H200", "nodes": 4}, headers=DEV)
    assert big.status_code == 403 and big.json()["error"]["code"] == "quota_exceeded"          # 32 GPUs > 24
    assert client.post("/v1/bare-metal", params=q(bm_project), json={"name": "mine", "gpu_type": "H200", "nodes": 1},
                       headers=APP).status_code == 404                     # no role on bare metal: hidden (SPEC.md 15.4)
    no_service = client.post("/v1/bare-metal", params=q(project), json={"name": "x1", "gpu_type": "H200", "nodes": 1}, headers=ADMIN)
    assert no_service.status_code == 403                                                    # not enabled in that project
    a = client.post("/v1/bare-metal", params=q(bm_project), json={"name": "mine", "gpu_type": "H200", "nodes": 1}, headers=DEV).json()
    assert [x["id"] for x in client.get("/v1/bare-metal", params=q(bm_project), headers=DEV).json()["items"]] == [a["id"]]
    # Another organisation sees nothing and cannot release it, even with the right ids.
    assert client.get("/v1/bare-metal", params=q(bm_project), headers=OTHER).status_code == 404
    assert client.delete(f"/v1/bare-metal/{a['id']}", params=q(bm_project), headers=OTHER).status_code == 404
    # The id under a different project of the same organisation is not found either.
    assert client.delete(f"/v1/bare-metal/{a['id']}", params=q(project), headers=ADMIN).status_code in (403, 404)


def test_ledger_never_takes_another_tenants_usage(client, project, clock):
    """A metering adapter that returned another organisation's line must not put it in this organisation's ledger."""
    harbour = client.get("/v1/organisation", headers=ADMIN).json()["id"]

    class Leaky:
        def compute_usage(self, org_id, start, end):
            stray = UsageLine("someone-else", "their-project", "inference", "ep", "gpu_seconds", 99.0, "GPU-seconds",
                              "gpu.H200.serving", start, end)
            return UsageReport([stray], end)

        def token_usage(self, org_id, start, end):
            return UsageReport([], end)

    mt._instance = Leaky()
    out = collect(client)
    assert out["usage"][harbour]["events"] == 0
    assert count(models.UsageEvent) == 0


def test_collection_runs_from_the_reconciler_on_its_interval(client, monkeypatch):
    from app import config
    from app.services import ledger
    runs = []
    monkeypatch.setattr(ledger, "run", lambda *a, **k: runs.append(1))
    monkeypatch.setattr(config, "COLLECT_INTERVAL", 300.0)
    monkeypatch.setattr(ledger, "_last_run", 0.0)
    with SessionLocal() as db:
        assert ledger.maybe_run(db, None, None, 1000.0) is True
        assert ledger.maybe_run(db, None, None, 1100.0) is False      # too soon
        assert ledger.maybe_run(db, None, None, 1300.0) is True
        monkeypatch.setattr(config, "COLLECT_INTERVAL", 0.0)
        assert ledger.maybe_run(db, None, None, 9999.0) is False      # 0 turns it off
    assert len(runs) == 2


def test_collect_is_operator_only(client):
    assert client.post("/v1/internal/usage/collect", json=WINDOW, headers=ADMIN).status_code == 403
