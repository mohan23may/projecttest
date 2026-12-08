"""Phase 5: usage read from metering and billing (SPEC.md 16.6, 17.2, 17.4, 17.5 and 17.6).

Acceptance tests 9, 22, 24, 25 and 26 are here, plus tenant isolation (test 1) for usage.
"""
import csv
import io
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.adapters import billing as bl, gateway as gw, metering as mt, serving as sv, storage as st, training as tr
from app.adapters.metering import UsageLine, UsageReport

from .conftest import ADMIN, APP, DEV, OTHER

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
T0 = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc).timestamp()


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture()
def clock(client):
    c = Clock()
    sv.get_serving().clock = c
    gw.get_gateway().clock = c
    tr._instance = tr.MockTraining(queued_seconds=0, running_seconds=10, clock=c)
    mt._instance = mt.MockMetering(clock=c)
    return c


def collected(client):
    """Run the usage collector and billing sync (phase 5a), as the reconciler would, then return the client."""
    r = client.post("/v1/internal/usage/collect", json={"from": "2026-11-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"},
                    headers=OPERATOR)
    assert r.status_code == 200, r.text
    return client


def q(project, **extra):
    return {"project_id": project["id"], **extra}


def window(**extra):
    return {"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z", **extra}


def base_version(client, project, headers=DEV):
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=headers).json()["items"]
    return next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]["id"]


def chat(client, project, endpoint_id, text, headers=DEV):
    r = client.post("/v1/playground/chat", params=q(project),
                    json={"endpoint_id": endpoint_id, "messages": [{"role": "user", "content": text}]}, headers=headers)
    assert r.status_code == 200, r.text


@pytest.fixture()
def activity(client, project, clock):
    """One dedicated endpoint serving for an hour with three requests, and one 10-second training job on 2 GPUs."""
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(project), json={"model_version_id": base_version(client, project)},
                headers=DEV)
    chat(client, project, ep["id"], "one two three four")
    chat(client, project, ep["id"], "one two three four")          # same prompt: read from the gateway's cache
    chat(client, project, ep["id"], "five six")
    d = client.post("/v1/datasets", params=q(project), json={"name": "chats"}, headers=DEV).json()
    st.get_storage().put(d["uri"], json.dumps({"prompt": "a", "completion": "b"}).encode())
    client.post(f"/v1/datasets/{d['id']}/complete", params=q(project), headers=DEV)
    job = client.post("/v1/training-jobs", params=q(project),
                      json={"base_model_version_id": base_version(client, project), "dataset_id": d["id"],
                            "output_model_name": "helpdesk", "gpu_type": "H200", "gpu_count": 2}, headers=DEV).json()
    clock.t += 3600
    return {"endpoint": ep, "job": job}


def by(lines, **match):
    return [l for l in lines if all(l[k] == v for k, v in match.items())]


def test_training_and_serving_in_one_response(client, project, activity):                   # test 9
    r = collected(client).get("/v1/usage", params=q(project, **window()), headers=DEV)
    assert r.status_code == 200, r.text
    rep = r.json()
    serving = by(rep["lines"], resource_kind="endpoint", meter="gpu_seconds")
    training = by(rep["lines"], resource_kind="training_job")
    assert [l["quantity"] for l in serving] == [3600] and serving[0]["sku"] == "gpu.H200.serving"
    assert [l["quantity"] for l in training] == [20] and training[0]["sku"] == "gpu.H200.training"
    assert training[0]["resource_name"].startswith("helpdesk")
    tokens = {l["meter"]: l["quantity"] for l in rep["lines"] if l["unit"] == "tokens"}
    assert tokens == {"input_tokens": 6, "cache_read_input_tokens": 4, "output_tokens": 12}
    t = rep["totals"]
    assert t["serving_gpu_hours"] == 1.0 and t["training_gpu_hours"] == round(20 / 3600, 4) and t["tokens"] == 22
    assert t["amount"] == pytest.approx(3.50 + 20 / 3600 * 3.50, abs=1e-5)                    # dedicated tokens are free
    assert rep["billing_mode"] == "usage" and rep["currency"] == "USD" and rep["data_as_of"].startswith("2026-12-07T11:00")


def test_console_counts_nothing(client, project, activity):                                  # test 24
    """The numbers come only from the MeteringAdapter: swap it and the response follows."""
    from app.main import app

    class Fixed:
        def compute_usage(self, org_id, start, end):
            line = UsageLine(org_id, project["id"], "inference", activity["endpoint"]["id"], "gpu_seconds", 7200.0,
                             "GPU-seconds", "gpu.H200.serving", start, end)
            return UsageReport([line], end)

        def token_usage(self, org_id, start, end):
            return UsageReport([], end)

    org = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    mt._instance = Fixed()           # the collector and the mock billing platform both read this metering feed
    try:
        rep = collected(client).get("/v1/usage", params=q(project, **window()), headers=DEV).json()
    finally:
        app.dependency_overrides.clear()
    assert [(l["quantity"], l["amount"]) for l in rep["lines"]] == [(7200.0, 7.0)]
    assert org


def test_serverless_tokens_are_priced(client, clock):
    p = client.post("/v1/projects", json={"name": "apps", "services": ["serverless", "models"]}, headers=ADMIN).json()
    ep = client.post("/v1/endpoints", params=q(p), json={"name": "shared", "type": "serverless"}, headers=ADMIN).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(p), json={"model_version_id": base_version(client, p, ADMIN)}, headers=ADMIN)
    chat(client, p, ep["id"], " ".join(["word"] * 500), headers=ADMIN)
    rep = collected(client).get("/v1/usage", params=q(p, **window()), headers=ADMIN).json()
    line = by(rep["lines"], meter="input_tokens")[0]
    assert line["sku"] == "serverless.input_tokens" and line["service_key"] == "serverless"
    assert line["amount"] == pytest.approx(500 * 0.20 / 1_000_000) and line["pricing_unit"] == "1M tokens"
    assert not by(rep["lines"], meter="gpu_seconds")                                         # no GPU time on serverless


def test_grouping(client, project, activity):
    for group in ("sku", "service", "resource", "day", "project", "meter"):
        r = collected(client).get("/v1/usage", params=q(project, group_by=group, **window()), headers=DEV).json()
        assert r["group_by"] == group and r["groups"]
    g = {x["key"]: x for x in collected(client).get("/v1/usage", params=q(project, group_by="resource", **window()), headers=DEV).json()["groups"]}
    assert g["chat"]["quantity_by_unit"] == {"GPU-seconds": 3600, "tokens": 22} and g["chat"]["amount"] == 3.5


def test_usage_is_split_by_day(client, project, clock):
    clock.t = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc).timestamp()
    client.post("/v1/endpoints", params=q(project), json={"name": "night", "gpu_type": "H200"}, headers=DEV)
    clock.t += 2 * 3600
    lines = collected(client).get("/v1/usage", params=q(project, **window()), headers=DEV).json()["lines"]
    assert [(l["day"], l["quantity"]) for l in by(lines, resource_name="night")] == [("2026-12-07", 3600), ("2026-12-08", 3600)]
    narrow = collected(client).get("/v1/usage", params=q(project, **{"from": "2026-12-08T00:00:00Z", "to": "2026-12-09T00:00:00Z"}),
                        headers=DEV).json()["lines"]
    assert [l["quantity"] for l in by(narrow, resource_name="night")] == [3600]


def test_deleted_endpoint_stops_accruing(client, project, activity, clock):
    client.delete(f"/v1/endpoints/{activity['endpoint']['id']}", params=q(project), headers=DEV)
    clock.t += 5 * 3600
    lines = collected(client).get("/v1/usage", params=q(project, **window()), headers=DEV).json()["lines"]
    assert by(lines, resource_name="chat", meter="gpu_seconds")[0]["quantity"] == 3600


def test_focus_export(client, project, activity):                                            # test 25
    r = collected(client).get("/v1/usage/export", params=q(project, format="focus", **window()), headers=DEV)
    assert r.status_code == 200 and r.headers["x-focus-version"] == "1.4" and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    required = {"BillingAccountId", "SubAccountId", "ServiceCategory", "SkuId", "ConsumedQuantity", "ConsumedUnit",
                "PricingQuantity", "PricingUnit", "ListCost", "BilledCost", "ChargePeriodStart", "ChargePeriodEnd"}
    assert required <= set(rows[0])
    keys = [(x["SkuId"], x["SubAccountId"], x["ChargePeriodStart"]) for x in rows]
    assert len(keys) == len(set(keys))                                                        # one row per SKU, project and day
    serving = next(x for x in rows if x["SkuId"] == "gpu.H200.serving")
    assert serving["ServiceCategory"] == "Compute" and float(serving["PricingQuantity"]) == 1.0 and serving["PricingUnit"] == "GPU-hour"
    assert float(serving["BilledCost"]) == 3.5 and serving["ChargePeriodEnd"].startswith("2026-12-08")
    assert next(x for x in rows if x["SkuId"] == "gpu.H200.training")["ServiceCategory"] == "AI and Machine Learning"
    plain = collected(client).get("/v1/usage/export", params=q(project, **window()), headers=DEV)
    assert plain.text.splitlines()[0].startswith("day,project,service_key")


def rival_org(client, billing_mode="usage", name="Rival"):
    org = client.post("/v1/internal/organisations", json={"name": name, "gpu_quota_total": 8, "billing_mode": billing_mode,
                                                           "admin_email": f"admin@{name.lower()}.test"}, headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": ["inference", "models", "k8s"]}, headers=OPERATOR)
    who = {"Authorization": f"Bearer dev:admin@{name.lower()}.test"}
    p = client.post("/v1/projects", json={"name": "lab", "gpu_quota": 4, "services": ["inference", "models"],
                                          "new_cluster": {"name": "c1", "type": "kubernetes", "gpu_type": "H200", "gpu_count": 4}},
                    headers=who).json()
    client.post("/v1/endpoints", params=q(p), json={"name": "theirs", "gpu_type": "H200"}, headers=who)
    return org, p, who


def test_contract_mode_shows_no_amounts(client, clock):                                       # test 26
    org, p, who = rival_org(client, billing_mode="contract", name="Bigco")
    clock.t += 3600
    rep = collected(client).get("/v1/usage", params=q(p, **window()), headers=who).json()
    assert rep["billing_mode"] == "contract" and rep["currency"] is None and rep["totals"]["amount"] is None
    assert rep["lines"] and all(l["amount"] is None for l in rep["lines"]) and rep["lines"][0]["quantity"] == 3600
    rows = list(csv.DictReader(io.StringIO(collected(client).get("/v1/usage/export", params=q(p, format="focus", **window()), headers=who).text)))
    assert rows[0]["BilledCost"] == ""


def test_contract_price_for_one_organisation_only(client, project, activity, clock):         # test 22
    harbour = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    bl.get_billing().contract_prices[(harbour, "gpu.H200.serving")] = Decimal("2.00")
    org, p, who = rival_org(client)
    clock.t += 3600
    mine = by(collected(client).get("/v1/usage", params=q(project, **window()), headers=DEV).json()["lines"], sku="gpu.H200.serving")[0]
    theirs = by(collected(client).get("/v1/usage", params=q(p, **window()), headers=who).json()["lines"], sku="gpu.H200.serving")[0]
    assert (mine["unit_price"], mine["contract_price"]) == (2.0, True) and mine["amount"] == pytest.approx(4.0)
    assert (theirs["unit_price"], theirs["contract_price"]) == (3.5, False) and theirs["amount"] == pytest.approx(3.5)
    focus = list(csv.DictReader(io.StringIO(collected(client).get("/v1/usage/export", params=q(project, format="focus", **window()),
                                                       headers=DEV).text)))
    row = next(x for x in focus if x["SkuId"] == "gpu.H200.serving")
    assert row["ListCost"] == "" and float(row["BilledCost"]) == pytest.approx(4.0)


def test_who_sees_what(client, project, activity, clock):                                    # test 1 and roles
    assert collected(client).get("/v1/usage", params=q(project, **window()), headers=APP).status_code == 200   # any role on the project
    assert collected(client).get("/v1/usage", params=window(), headers=DEV).status_code == 403                 # whole organisation: admins
    whole = collected(client).get("/v1/usage", params=window(group_by="project"), headers=ADMIN).json()
    assert [g["key"] for g in whole["groups"]] == ["demo-prod"]
    assert collected(client).get("/v1/usage", params=q(project, **window()), headers=OTHER).status_code == 404
    assert collected(client).get("/v1/usage/export", params=q(project, **window()), headers=OTHER).status_code == 404
    org, p, who = rival_org(client)
    clock.t += 60
    theirs = collected(client).get("/v1/usage", params=window(), headers=who).json()
    assert {l["project_id"] for l in theirs["lines"]} == {p["id"]}
    assert collected(client).get("/v1/usage", params=q(project, **window()), headers=who).status_code == 404


def test_bad_windows(client, project):
    assert collected(client).get("/v1/usage", params=q(project, **{"from": "2026-12-10T00:00:00Z", "to": "2026-12-01T00:00:00Z"}),
                      headers=DEV).status_code == 422
    assert collected(client).get("/v1/usage", params=q(project, **{"from": "2024-01-01T00:00:00Z", "to": "2026-12-01T00:00:00Z"}),
                      headers=DEV).status_code == 422
    assert collected(client).get("/v1/usage", params=q(project), headers=DEV).status_code == 200          # defaults to this month


def test_one_project_never_shows_another(client, project, activity, clock):
    p = client.post("/v1/projects", json={"name": "apps", "services": ["serverless", "models"]}, headers=ADMIN).json()
    ep = client.post("/v1/endpoints", params=q(p), json={"name": "shared", "type": "serverless"}, headers=ADMIN).json()
    client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(p), json={"model_version_id": base_version(client, p, ADMIN)}, headers=ADMIN)
    chat(client, p, ep["id"], "hello", headers=ADMIN)
    mine = collected(client).get("/v1/usage", params=q(project, **window()), headers=DEV).json()["lines"]
    assert {l["project_id"] for l in mine} == {project["id"]}
    whole = collected(client).get("/v1/usage", params=window(group_by="project"), headers=ADMIN).json()
    assert {g["key"] for g in whole["groups"]} == {"demo-prod", "apps"}
