"""Orders, the ledger and billing for the platform.

E1 order to tenant (one tenant id in the orchestration mock and the billing account), E2 thin slice (tenant,
cluster, endpoint, ledger record with the right tenant and SKU), E8 ledger to invoice (one cycle reconciles within
tolerance, and a gap is reported), E9 the usage view matches the invoice, C.11 marketplace purchases, C.13
confidential AI behind its availability flag, and E3 tenant isolation for each of these resources.
"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app import config, models
from app.adapters.billing import get_billing
from app.adapters.orchestration import get_orchestration
from app.db import SessionLocal
from app.products.platform import adapters as pa, models as pm, reconciliation

from .conftest import ADMIN, DEV, OTHER
from .platform_util import OPERATOR, as_user, bank_project, clock, err, get_cluster, make_cluster, new_project, order, q  # noqa: F401

DAY = {"day": "2026-12-07"}
PERIOD = {"from": "2026-12-07T00:00:00Z", "to": "2026-12-08T00:00:00Z"}


def org_of(client, headers):
    return client.get("/v1/organisation", headers=headers).json()["id"]


def base_version(client, project, headers):
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=headers).json()["items"]
    return next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]["id"]


# ------------------------------------------------------------------ E1 and E2

def test_order_creates_tenant_with_one_id_in_both_systems(client):                                  # E1
    o, who = order(client, "Northwind Labs", ref="ord-001", skus=("k8s-h200-node", "inst-h200-1x"))
    tenant = o["detail"]["tenant_id"]
    assert o["status"] == "completed" and o["organisation_id"] == tenant
    assert org_of(client, who) == tenant                                                          # the admin signs in to it
    assert ("create_org", tenant) in get_orchestration().calls                                    # orchestration tenant
    account = get_billing().account(tenant)                                                        # billing account
    assert account["tenant_id"] == tenant and account["account_id"] == o["detail"]["billing_account_id"]
    assert account["rafay_org_id"] == o["detail"]["rafay_org_id"]
    services = {e["key"] for e in client.get("/v1/organisation/entitlements", headers=who).json() if e["entitled"]}
    assert services == {"k8s", "gpu_instances", "inference", "models", "observability", "security"}
    again = client.post("/v1/internal/platform/orders", json={"order_ref": "ord-001", "customer_name": "Northwind Labs",
                                                              "admin_email": "admin@northwind.test"}, headers=OPERATOR)
    assert again.json()["id"] == o["id"]                                                          # retry: nothing new
    assert sum(1 for c in get_orchestration().calls if c[0] == "create_org") == 1
    clash = client.post("/v1/internal/platform/orders", json={"order_ref": "ord-002", "customer_name": "Northwind Labs",
                                                              "admin_email": "x@northwind.test"}, headers=OPERATOR)
    assert clash.status_code == 409
    assert client.post("/v1/internal/platform/orders", json={"order_ref": "ord-003", "customer_name": "Bad", "admin_email": "a@b.test",
                                                             "skus": ["nope"]}, headers=OPERATOR).status_code == 422
    assert client.post("/v1/internal/platform/orders", json={}, headers=ADMIN).status_code == 403
    assert client.get(f"/v1/internal/platform/orders/{o['id']}", headers=OPERATOR).json()["order_ref"] == "ord-001"


def test_order_records_the_deployment_profile_per_tenant(client):                                   # profiles
    """tenancy and connectivity are kept on the order; each tenant sees only its own orders (E3)."""
    base = {"customer_name": "Contoso Air", "admin_email": "admin@contoso.test", "skus": ["k8s-h200-node"]}
    r = client.post("/v1/internal/platform/orders", headers=OPERATOR,
                    json={**base, "order_ref": "ord-contoso", "tenancy": "dedicated", "connectivity": "airgapped"})
    assert r.status_code == 201, r.text
    d = r.json()["detail"]
    assert (d["tenancy"], d["connectivity"], d["deployment_profile"]) == ("dedicated", "airgapped", "airgapped")
    shared, other = order(client, "Fabrikam Labs")
    assert (shared["detail"]["tenancy"], shared["detail"]["connectivity"], shared["detail"]["deployment_profile"]) == \
        ("shared", "connected", "shared")
    contoso = as_user("admin@contoso.test")
    mine = client.get("/v1/platform/orders", headers=contoso).json()["items"]
    assert [o["order_ref"] for o in mine] == ["ord-contoso"] and mine[0]["detail"]["tenancy"] == "dedicated"
    theirs = client.get("/v1/platform/orders", headers=other).json()["items"]
    assert [o["order_ref"] for o in theirs] == ["ord-fabrikam"] and theirs[0]["detail"]["connectivity"] == "connected"
    for bad in ({"tenancy": "hybrid"}, {"connectivity": "offline"}):
        r = client.post("/v1/internal/platform/orders", headers=OPERATOR, json={**base, "order_ref": "ord-bad", **bad})
        assert r.status_code == 422, bad


def test_thin_slice_tenant_cluster_endpoint_ledger(client, clock):                                 # E2 (F.8)
    o, who = order(client, "Northwind Labs", skus=("k8s-h200-node",), services=("inference", "models"))
    tenant = o["detail"]["tenant_id"]
    p = new_project(client, who, "slice", ("k8s", "inference", "models"), quota=8)
    c = make_cluster(client, p, who)
    clock.t += 31
    assert get_cluster(client, p, c, who)["status"] == "ready"
    ep = client.post("/v1/endpoints", params=q(p), json={"name": "chat", "gpu_type": "H200"}, headers=who)
    assert ep.status_code == 201, ep.text
    d = client.post(f"/v1/endpoints/{ep.json()['id']}/deploy", params=q(p),
                    json={"model_version_id": base_version(client, p, who)}, headers=who)
    assert d.status_code == 200, d.text
    clock.t += 3600
    assert client.post("/v1/internal/usage/collect", json={"organisation_ids": [tenant], **PERIOD}, headers=OPERATOR).status_code == 200
    with SessionLocal() as db:
        events = list(db.scalars(select(models.UsageEvent).where(models.UsageEvent.resource_id == ep.json()["id"])))
        cluster_events = list(db.scalars(select(models.UsageEvent).where(models.UsageEvent.resource_id == c["id"])))
    assert [(e.organisation_id, e.project_id, e.sku, float(e.quantity)) for e in events] == [(tenant, p["id"], "gpu.H200.serving", 3600.0)]
    assert [(e.organisation_id, e.sku, e.service_key) for e in cluster_events] == [(tenant, "gpu.H200.cluster", "k8s")]


# ------------------------------------------------------------------ E8 and E9

@pytest.fixture()
def cycle(client, clock):
    """A day of platform usage for Harbour Bank: a cluster scaled once, a fractional VM for an hour, an endpoint."""
    p = bank_project(client)
    c = make_cluster(client, p)
    clock.t += 3600
    client.post(f"/v1/platform/clusters/{c['id']}/scale", params=q(p), json={"nodes": 2}, headers=DEV)
    vm = client.post("/v1/platform/instances", params=q(p), json={"name": "vm1", "sku_id": "vm-h100-half"}, headers=DEV).json()
    ep = client.post("/v1/endpoints", params=q(p), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(p), json={"model_version_id": base_version(client, p, DEV)}, headers=DEV)
    clock.t += 3600
    client.delete(f"/v1/platform/instances/{vm['id']}", params=q(p), headers=DEV)
    clock.t += 15 * 3600                                       # past midnight: the day is complete
    return {"project": p, "cluster": c, "vm": vm, "endpoint": ep, "org": org_of(client, ADMIN)}


def run(client, cycle, **extra):
    r = client.post("/v1/internal/platform/reconcile", json={**DAY, "organisation_ids": [cycle["org"]], **extra}, headers=OPERATOR)
    assert r.status_code == 200, r.text
    return r.json()["runs"][0]


def test_one_cycle_reconciles_within_tolerance(client, cycle):                                     # E8
    rep = run(client, cycle)
    assert rep["status"] == "reconciled", rep["checks"]
    checks = rep["checks"]
    by_sku = {i["key"]: i for i in checks["ledger_vs_billing"]}
    # 1 node (8 GPUs) 10:00-11:00, then 2 nodes 11:00 to midnight
    assert Decimal(by_sku["gpu.H200.cluster"]["ledger"]) == 8 * 3600 + 16 * 13 * 3600
    assert Decimal(by_sku["gpu.H100.vm_fractional"]["ledger"]) == 1800
    inventory = {i["key"]: i for i in checks["ledger_vs_inventory"]}
    assert inventory[cycle["cluster"]["id"]]["difference_pct"] == 0 and inventory[cycle["vm"]["id"]]["difference_pct"] == 0
    assert checks["shadow_vs_invoice"][0]["within_tolerance"] and Decimal(checks["shadow_vs_invoice"][0]["ledger"]) > 0
    assert rep["period_start"].startswith("2026-12-07T00:00") and rep["tolerance_pct"] == config.RECONCILE_TOLERANCE_PCT
    again = run(client, cycle)                                                                     # re-running replaces
    assert again["id"] == rep["id"]
    runs = client.get("/v1/internal/platform/reconciliation-runs", params={"organisation_id": cycle["org"]}, headers=OPERATOR).json()["items"]
    assert len(runs) == 1
    assert client.get("/v1/platform/billing/reconciliation", headers=ADMIN).json()["items"][0]["status"] == "reconciled"


def test_a_billing_gap_is_reported(client, cycle):                                                 # E8
    get_billing().drop_skus = {"gpu.H100.vm_fractional"}         # the billing platform did not rate the VM
    rep = run(client, cycle)
    assert rep["status"] == "mismatch"
    gap = next(i for i in rep["checks"]["ledger_vs_billing"] if i["key"] == "gpu.H100.vm_fractional")
    assert gap["within_tolerance"] is False and gap["other"] == "0"
    assert rep["checks"]["shadow_vs_invoice"][0]["within_tolerance"] is False


def test_ledger_drift_against_allocations_uses_the_tolerance(client, cycle):                         # E8, C.6
    run(client, cycle)
    with SessionLocal() as db:
        org = db.get(models.Organisation, cycle["org"])
        ev = db.scalar(select(models.UsageEvent).where(models.UsageEvent.resource_id == cycle["vm"]["id"]))
        ev.quantity = str(Decimal(ev.quantity) * Decimal("1.001"))        # 0.1%: inside the 0.5% tolerance
        db.commit()
        start, end = reconciliation.day_window(date(2026, 12, 7))
        inv ={i["key"]: i for i in reconciliation.reconcile(db, get_billing(), org, start, end).checks["ledger_vs_inventory"]}
        assert inv[cycle["vm"]["id"]]["within_tolerance"] is True
        ev.quantity = str(Decimal(ev.quantity) * Decimal("1.05"))         # 5%: outside it
        db.commit()
        r = reconciliation.reconcile(db, get_billing(), org, start, end)
        assert r.status == "mismatch"
        assert {i["key"]: i for i in r.checks["ledger_vs_inventory"]}[cycle["vm"]["id"]]["within_tolerance"] is False


def test_usage_view_matches_the_invoice(client, cycle):                                             # E9 (C.5)
    run(client, cycle)
    check = client.get("/v1/platform/billing/invoice-check", params=PERIOD, headers=ADMIN).json()
    assert check["matches"] is True and check["console_total"] > 0 and check["pending_lines"] == 0
    usage = client.get("/v1/usage", params=PERIOD, headers=ADMIN).json()                          # the customer's own view
    invoice = client.get("/v1/platform/billing/invoices", headers=ADMIN).json()["items"][-1]
    assert usage["totals"]["amount"] == pytest.approx(float(invoice["total"]), abs=0.01)
    shadow = client.get("/v1/platform/billing/shadow-invoice", params=PERIOD, headers=ADMIN).json()
    assert Decimal(shadow["total"]) == Decimal(invoice["total"])
    assert {l["sku"] for l in shadow["lines"]} >= {"gpu.H200.cluster", "gpu.H100.vm_fractional", "gpu.H200.serving"}
    assert client.get("/v1/platform/billing/invoice-check", params=PERIOD, headers=DEV).status_code == 403


def test_billing_views_are_tenant_isolated(client, cycle):                                         # E3
    run(client, cycle)
    assert client.get("/v1/platform/billing/reconciliation", headers=OTHER).json()["items"] == []
    assert client.get("/v1/platform/billing/invoices", headers=OTHER).json()["items"] == []
    shadow = client.get("/v1/platform/billing/shadow-invoice", params=PERIOD, headers=OTHER).json()
    assert shadow["lines"] == [] and shadow["total"] == "0"
    assert client.get("/v1/internal/platform/reconciliation-runs", headers=ADMIN).status_code == 403


# ------------------------------------------------------------------ C.11 marketplace

def test_marketplace_purchase_creates_entitlement_and_order(client):                                # C.11
    items = client.get("/v1/platform/marketplace", headers=DEV).json()["items"]
    assert {i["id"] for i in items} == {"mkt-vector-db", "mkt-guard-model"}
    r = client.post("/v1/platform/marketplace/purchases", json={"sku_id": "mkt-vector-db", "order_ref": "mkt-1"}, headers=ADMIN)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["order"]["kind"] == "marketplace" and body["order"]["detail"]["partner"] == "Example Partner A"
    assert body["entitlement"]["sku_id"] == "mkt-vector-db" and body["entitlement"]["order_id"] == body["order"]["id"]
    assert get_billing().subscriptions[-1]["sku"] == "marketplace.vector-database"
    again = client.post("/v1/platform/marketplace/purchases", json={"sku_id": "mkt-vector-db", "order_ref": "mkt-1"}, headers=ADMIN)
    assert again.json()["order"]["id"] == body["order"]["id"] and len(get_billing().subscriptions) == 1
    assert [e["sku_id"] for e in client.get("/v1/platform/marketplace/entitlements", headers=DEV).json()["items"]] == ["mkt-vector-db"]
    assert [o["kind"] for o in client.get("/v1/platform/orders", headers=ADMIN).json()["items"]] == ["tenant", "marketplace"]  # the seeded tenant order first
    assert client.post("/v1/platform/marketplace/purchases", json={"sku_id": "mkt-vector-db"}, headers=DEV).status_code == 403
    assert err(client.post("/v1/platform/marketplace/purchases", json={"sku_id": "vm-h100-1x"}, headers=ADMIN)) == "invalid_request"
    assert err(client.post("/v1/platform/marketplace/purchases", json={"sku_id": "mkt-guard-model", "region": "au-mel-1"},
                           headers=ADMIN)) == "not_offered_in_region"
    # E3: another tenant sees nothing, and cannot reuse the order reference
    assert client.get("/v1/platform/marketplace/entitlements", headers=OTHER).json()["items"] == []
    assert client.get("/v1/platform/orders", headers=OTHER).json()["items"] == []
    assert client.post("/v1/platform/marketplace/purchases", json={"sku_id": "mkt-vector-db", "order_ref": "mkt-1"},
                       headers=OTHER).status_code == 409


# ------------------------------------------------------------------ C.13 confidential AI

@pytest.fixture()
def enclave_project(client):
    harbour = org_of(client, ADMIN)
    services = ["k8s", "slurm", "gpu_instances", "jobs", "models", "inference", "serverless", "confidential_ai"]
    client.put(f"/v1/internal/organisations/{harbour}/entitlements", json={"services": services}, headers=OPERATOR)
    return bank_project(client, services=("confidential_ai", "k8s"), name="secure")


def test_confidential_ai_is_not_available_by_default(client, enclave_project):                       # C.13
    r = client.post("/v1/platform/enclaves", params=q(enclave_project), json={"name": "e1"}, headers=DEV)
    assert r.status_code == 503 and err(r) == "not_available"
    assert err(client.get("/v1/platform/enclaves", params=q(enclave_project), headers=DEV)) == "not_available"


def test_enclave_with_attestation_when_enabled(client, enclave_project, monkeypatch):                # C.13
    monkeypatch.setattr(config, "CONFIDENTIAL_AI_AVAILABLE", True)
    p = enclave_project
    r = client.post("/v1/platform/enclaves", params=q(p), json={"name": "e1"}, headers=DEV)
    assert r.status_code == 201, r.text
    e = r.json()
    assert (e["region"], e["status"]) == ("au-syd-1", "running")
    att = client.get(f"/v1/platform/enclaves/{e['id']}/attestation", params=q(p, nonce="nonce-12345678"), headers=DEV)
    assert att.status_code == 200
    ev = att.json()["evidence"]
    assert ev["nonce"] == "nonce-12345678" and ev["verified"] is True and len(ev["measurement"]) == 64
    assert err(client.post("/v1/platform/enclaves", params=q(p), json={"name": "e2", "region": "au-mel-1"}, headers=DEV)) == "not_offered_in_region"
    # E3
    assert client.get(f"/v1/platform/enclaves/{e['id']}/attestation", params=q(p, nonce="nonce-12345678"), headers=OTHER).status_code == 404
    assert client.get("/v1/platform/enclaves", params=q(p), headers=OTHER).status_code == 404
    assert client.delete(f"/v1/platform/enclaves/{e['id']}", params=q(p), headers=DEV).json()["status"] == "deleted"
    assert client.get(f"/v1/platform/enclaves/{e['id']}/attestation", params=q(p, nonce="nonce-12345678"), headers=DEV).status_code == 404


def test_vast_enclave_adapter_is_not_built(monkeypatch):
    monkeypatch.setattr(config, "ENCLAVE_ADAPTER", "vast")
    monkeypatch.setattr(pa, "_enclaves", None)
    with pytest.raises(NotImplementedError, match="VAST"):
        pa.get_enclaves().create("o", "p", "e", "au-syd-1")


def test_real_billing_platform_is_not_built(client, monkeypatch):
    from app.adapters import billing
    monkeypatch.setattr(billing, "_instance", billing.NotBuiltBilling())
    with pytest.raises(NotImplementedError):
        pa.get_platform_billing().create_account("t", "n", "usage", None)


def test_allocation_records_are_per_tenant(client, cycle):
    with SessionLocal() as db:
        orgs = set(db.scalars(select(pm.Allocation.organisation_id)))
    assert orgs == {cycle["org"]}


def test_invoice_check_rounds_like_the_screen_and_uses_the_reconciliation_rule(client, monkeypatch):
    """3.745 shown as 3.75 against an invoice of 3.74: a one-cent rounding gap is within the 0.5% tolerance, the same
    rule the daily reconciliation uses; a gap over the tolerance is a mismatch in both."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app import config
    from app.products.platform import reconciliation as rc

    class Billing:
        total = "3.74"

        def issue_invoice(self, org_id, start, end):
            return {"invoice_id": "inv-1", "total": self.total}

    usage = {"totals": {"amount": 3.745, "pending_lines": 0}}
    monkeypatch.setattr(rc.usage_svc, "report", lambda *a, **k: usage)
    start, end = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 12, 1, tzinfo=timezone.utc)
    with SessionLocal() as db:
        org = SimpleNamespace(id="org-x")
        b = Billing()
        c = rc.invoice_check(db, b, org, start, end)
        assert (c["console_total"], c["invoice_total"], c["difference"]) == (3.75, 3.74, 0.01)
        assert c["matches"] is True and c["tolerance_pct"] == config.RECONCILE_TOLERANCE_PCT == 0.5
        assert c["difference_pct"] == round(rc.within(3.75, 3.74, 0.5)[0], 4) and c["tolerance_amount"] == 0.02
        assert rc._item("x", Decimal("3.75"), Decimal("3.74"), 0.5)["within_tolerance"] is True
        b.total = "3.70"                                                   # 1.3%: outside the rule in both
        c = rc.invoice_check(db, b, org, start, end)
        assert c["matches"] is False and rc._item("x", Decimal("3.75"), Decimal("3.70"), 0.5)["within_tolerance"] is False
