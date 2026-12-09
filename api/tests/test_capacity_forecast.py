"""Capacity planning (docs/FORECAST.md): the demand pipeline (CRUD, stages, permissions, audit, tenant isolation) and
the forecast (baseline from metering, P50, P90 and committed, supply from reservations and quota, shortfalls,
recommendations on the reservation rule shared with the assistant, data gaps, and what a project member sees)."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.products.capacity import forecast as fc, rule
from app.products.platform import adapters as pa

from .conftest import ADMIN, APP, DEV, OTHER
from .platform_util import OPERATOR, clock, new_project, q  # noqa: F401


def month(offset: int) -> str:
    now = datetime.now(timezone.utc)
    i = now.year * 12 + now.month - 1 + offset
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def setup_bank(client, quotas=None):
    org = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    client.put(f"/v1/internal/organisations/{org}/entitlements", headers=OPERATOR,
               json={"services": ["k8s", "slurm", "gpu_instances", "jobs", "models", "inference", "serverless"]})
    if quotas:
        assert client.put(f"/v1/internal/platform/organisations/{org}/quotas", headers=OPERATOR,
                          json={"quotas": quotas}).status_code == 200
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    grants = [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
              {"principal_type": "group", "principal_id": groups["Applications"], "role": "inference_user", "services": ["inference"]}]
    a = new_project(client, ADMIN, name="alpha", services=("k8s", "gpu_instances", "models", "inference"), quota=16, grants=grants)
    b = new_project(client, ADMIN, name="beta", services=("k8s", "gpu_instances"), quota=16)
    return org, a, b


def add(client, project, headers=ADMIN, **kw):
    body = {"name": "item", "kind": "training", "gpu_type": "H200", "gpu_count": 8, "start_month": month(0), "stage": "proposed", **kw}
    return client.post(f"/v1/projects/{project['id']}/capacity-demand", json=body, headers=headers)


def fc_get(client, headers=ADMIN, **params):
    return client.get("/v1/capacity/forecast", params=params, headers=headers)


# ------------------------------------------------------------------ pipeline

def test_demand_crud_stages_and_audit(client):
    _, a, _ = setup_bank(client)
    r = add(client, a, DEV, name="retrain", note="quarterly risk retrain", every_months=3, duration_months=1)
    assert r.status_code == 201, r.text
    item = r.json()
    assert (item["stage"], item["likelihood"], item["region"], item["every_months"], item["ongoing"]) == ("proposed", 0.5, "au-syd-1", 3, False)
    assert add(client, a, DEV, name="xx", stage="approved").json()["error"]["code"] == "role_not_allowed"
    url = f"/v1/projects/{a['id']}/capacity-demand/{item['id']}"
    assert client.patch(url, json={"stage": "approved"}, headers=DEV).json()["error"]["code"] == "role_not_allowed"
    ok = client.patch(url, json={"gpu_count": 16, "stage": "idea"}, headers=DEV).json()
    assert (ok["gpu_count"], ok["stage"], ok["likelihood"]) == (16, "idea", 0.2)
    ap = client.patch(url, json={"stage": "approved"}, headers=ADMIN).json()
    assert (ap["stage"], ap["likelihood"], ap["decided_by"]) == ("approved", 0.8, "admin@harbourbank.test")
    # Once approved, a member can no longer change or delete it.
    assert client.patch(url, json={"gpu_count": 4}, headers=DEV).status_code == 403
    assert client.delete(url, headers=DEV).status_code == 403
    assert client.patch(url, json={"likelihood": 0.9}, headers=ADMIN).json()["likelihood"] == 0.9
    assert client.patch(url, json={"duration_months": 4}, headers=ADMIN).json()["error"]["code"] == "invalid_request"
    assert client.patch(url, json={"ongoing": True}, headers=ADMIN).json()["ongoing"] is True
    lst = client.get(f"/v1/projects/{a['id']}/capacity-demand", headers=APP).json()
    assert [i["name"] for i in lst["items"]] == ["retrain"] and lst["stages"]["committed"] == 1.0
    # The audit holds ids and fields only: the note's text is never recorded.
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as s:
        rows = [x for x in s.query(models.AuditLog).all() if x.action.startswith("capacity_demand.")]
    assert [x.action for x in rows][:2] == ["capacity_demand.create", "capacity_demand.update"]
    assert rows[0].detail["after"]["note"] is True and "quarterly" not in str([x.detail for x in rows])
    assert client.delete(url, headers=ADMIN).status_code == 204
    assert client.get(url, headers=ADMIN).status_code == 404


def test_demand_validation_and_roles(client):
    _, a, _ = setup_bank(client)
    assert add(client, a, APP).json()["error"]["code"] == "role_not_allowed"         # inference users read only
    assert add(client, a, gpu_type="A100").status_code == 422
    assert add(client, a, start_month="2027-13").status_code == 422
    assert add(client, a, every_months=2, duration_months=3).status_code == 422
    assert add(client, a, region="xx-nope-1").json()["error"]["code"] == "invalid_request"
    assert add(client, a, extra=1).status_code == 422
    assert client.get("/v1/capacity/demand", headers=DEV).json()["error"]["code"] == "role_not_allowed"


def test_demand_tenant_isolation(client):
    _, a, _ = setup_bank(client)
    item = add(client, a).json()
    base = f"/v1/projects/{a['id']}/capacity-demand"
    assert client.get(base, headers=OTHER).status_code == 404
    assert client.get(f"{base}/{item['id']}", headers=OTHER).status_code == 404
    assert client.patch(f"{base}/{item['id']}", json={"gpu_count": 1}, headers=OTHER).status_code == 404
    assert client.delete(f"{base}/{item['id']}", headers=OTHER).status_code == 404
    assert add(client, a, OTHER).status_code == 404
    assert client.get("/v1/capacity/demand", headers=OTHER).json()["items"] == []
    other = client.get("/v1/capacity/forecast", headers=OTHER).json()
    assert other["items"] == [] and other["projects"] == []
    assert client.get("/v1/capacity/forecast", params={"project_id": a["id"]}, headers=OTHER).status_code == 404
    # An item id from another project of the same organisation is not found under this one.
    _, _, b = None, None, client.get("/v1/projects", headers=ADMIN).json()[-1]
    assert client.get(f"/v1/projects/{b['id']}/capacity-demand/{item['id']}", headers=ADMIN).status_code == 404


# ------------------------------------------------------------------ forecast

def test_forecast_method_p50_p90_and_committed(client):
    _, a, b = setup_bank(client, {"H200": 32, "H100": 16})
    add(client, a, name="approved", stage="approved", start_month=month(1))                     # 8 x 0.8
    add(client, a, name="proposed", stage="proposed", gpu_count=16, start_month=month(2), every_months=3, duration_months=1)
    add(client, b, name="committed", stage="committed", gpu_type="H100", start_month=month(0), duration_months=3)
    add(client, b, name="idea", stage="idea", gpu_type="H100", start_month=month(3))
    f = fc_get(client).json()
    assert (f["scope"], f["horizon"], f["scenario"], len(f["months"])) == ("organisation", 6, "likely", 6)
    for key in ("baseline", "p50", "p90", "supply", "reservation_rule"):
        assert key in f["method"]
    h200 = next(s for s in f["series"] if s["gpu_type"] == "H200")
    m = h200["months"]
    assert [x["demand"]["p50"] for x in m] == [0, 6.4, 14.4, 6.4, 6.4, 14.4]
    # P90: the approved item in full (8), the proposed one at 8 + 1.2816 x sqrt(0.25 x 256) = 18.3; together capped at 24.
    assert [x["demand"]["p90"] for x in m] == [0, 8, 24, 8, 8, 24]
    assert [x["demand"]["committed"] for x in m] == [0] * 6
    assert m[0]["supply"] == {"reserved": 0, "on_demand": 32, "total": 32, "binding": "quota"}
    h100 = next(s for s in f["series"] if s["gpu_type"] == "H100")
    assert [x["demand"]["committed"] for x in h100["months"]][:4] == [8, 8, 8, 0]
    assert h100["months"][3]["demand"]["p50"] == 0                       # ideas do not count in "likely"
    every = fc_get(client, scenario="all").json()
    assert next(s for s in every["series"] if s["gpu_type"] == "H100")["months"][3]["demand"]["p50"] == 1.6
    only = fc_get(client, scenario="committed").json()
    assert next(s for s in only["series"] if s["gpu_type"] == "H200")["months"][1]["demand"]["p50"] == 0
    assert fc_get(client, horizon=18).json()["horizon"] == 18
    assert fc_get(client, horizon=19).status_code == 422
    assert fc_get(client, scenario="maybe").status_code == 422
    assert [s["gpu_type"] for s in fc_get(client, gpu_type="H100").json()["series"]] == ["H100"]
    assert fc_get(client, region="xx-nope-1").status_code == 422
    assert {g["source"] for g in f["data_gaps"]} >= {"usage:alpha", "usage:beta"}


def test_forecast_baseline_from_metering_shortfall_and_recommendations(client, clock):
    _, a, b = setup_bank(client, {"H200": 16, "H100": 16})
    # 8 H200 running for a day in alpha: the run rate is 8, held flat (history too short for a trend).
    clock.t = datetime.now(timezone.utc).timestamp() - 86400
    r = client.post("/v1/platform/clusters", params=q(a), json={"name": "alpha-k8s", "shape": "k8s-h200-small"}, headers=ADMIN)
    assert r.status_code == 201, r.text
    clock.t = datetime.now(timezone.utc).timestamp()
    add(client, a, name="expansion", kind="inference", stage="approved", start_month=month(1))     # 6.4
    add(client, b, name="retrain", stage="proposed", gpu_count=16, start_month=month(2), duration_months=1)  # 8
    f = fc_get(client).json()
    alpha = next(p for p in f["projects"] if p["project"] == "alpha")
    assert alpha["baseline"]["H200"] == pytest.approx(8, abs=0.1) and alpha["trend"] == {}
    assert "trend" in {g["source"] for g in f["data_gaps"]}
    h200 = next(s for s in f["series"] if s["gpu_type"] == "H200")["months"]
    assert [x["status"] for x in h200[:4]] == ["ok", "ok", "short", "ok"]             # 8 + 6.4 + 8 against a quota of 16
    sf = f["shortfalls"][0]
    assert (sf["gpu_type"], sf["first_month"], sf["peak_month"], sf["binding"], sf["region"]) == ("H200", month(2), month(2), "quota", "au-syd-1")
    assert sf["gpus_needed"] == 7 and [c["name"] for c in sf["contributors"]] == ["Run rate today", "retrain", "expansion"]
    kinds = [r["kind"] for r in f["recommendations"]]
    assert kinds[:2] == ["raise_quota", "reserve"]
    quota = f["recommendations"][0]
    assert quota["title"] == "Raise the H200 quota from 16 to 23" and quota["recommended"]
    res = f["recommendations"][1]
    assert res["title"] == f"Reserve 8 x H200 from {fc.month_label(fc.parse_month(month(1)))} for 5 months"
    assert res["draft"] == {"form": "reservation", "fields": {"region": "au-syd-1", "gpu_type": "H200", "gpus": 8, "months": 5,
                                                             "start_month": month(1)}}
    # The shared rule decides it, with the BillingAdapter's rates.
    d = rule.decide(8, 5, res["numbers"]["expected_gpu_hours"], Decimal("2.80"), Decimal("3.50"))
    assert res["recommended"] is d["reserve_cheaper"] is True
    assert res["cost"]["amount"] == "81760.00" and res["cost"]["sku"] == "gpu.H200.instance_reserved"
    assert rule.RULE in res["why"] and "81,760.00 USD committed" in res["why"]
    assert {"pipeline", "prices", "metering"} <= set(res["citations"])
    assert {c["id"] for c in f["citations"]} >= set(res["citations"])
    # Use this: the drafted reservation starts on the 1st of that month.
    made = client.post("/v1/platform/reservations", json=res["draft"]["fields"], headers=ADMIN)
    assert made.status_code == 201, made.text
    assert made.json()["starts_at"].startswith(month(1) + "-01T00:00:00")
    after = fc_get(client).json()
    h200 = next(s for s in after["series"] if s["gpu_type"] == "H200")["months"]
    assert (h200[0]["supply"]["reserved"], h200[1]["supply"]["reserved"]) == (0, 8)
    assert h200[1]["reserved_utilisation_pct"] == 100
    assert "reserve" not in [r["kind"] for r in after["recommendations"] if r["gpu_type"] == "H200"]


def test_forecast_contract_billing_hides_amounts_and_missing_price(client, clock):
    _, a, _ = setup_bank(client, {"H200": 64, "H100": 64})
    add(client, a, name="h100-firm", gpu_type="H100", stage="committed", start_month=month(0))
    from app.models import Organisation
    from app.db import SessionLocal
    f = fc_get(client).json()
    rec = next(r for r in f["recommendations"] if r["kind"] == "reserve")
    assert rec["gpu_type"] == "H100" and rec["recommended"] is False and rec["cost"]["missing"] == "price"
    assert "price:H100" in {g["source"] for g in f["data_gaps"]}
    add(client, a, name="h200-firm", stage="committed", start_month=month(0))
    with SessionLocal() as s:
        s.get(Organisation, client.get("/v1/organisation", headers=ADMIN).json()["id"]).billing_mode = "contract"
        s.commit()
    f = fc_get(client).json()
    rec = next(r for r in f["recommendations"] if r["kind"] == "reserve" and r["gpu_type"] == "H200")
    assert rec["cost"]["amount"] is None and "USD" not in rec["why"] and f["currency"] is None
    assert "amounts" in {g["source"] for g in f["data_gaps"]}


def test_forecast_member_sees_only_their_project(client):
    _, a, b = setup_bank(client, {"H200": 32})
    add(client, a, name="mine", stage="proposed")
    add(client, b, name="theirs", stage="committed")
    assert fc_get(client, DEV).json()["error"]["code"] == "role_not_allowed"       # no project: the org-wide view is for admins
    assert fc_get(client, DEV, project_id=b["id"]).status_code == 404              # not a member of beta
    f = fc_get(client, DEV, project_id=a["id"]).json()
    assert f["scope"] == "project" and f["recommendations"] == [] and f["shortfalls"] == []
    assert [i["name"] for i in f["items"]] == ["mine"] and [p["project"] for p in f["projects"]] == ["alpha"]
    h200 = next(s for s in f["series"] if s["gpu_type"] == "H200")
    assert h200["quota"] is None and h200["pool"] is None
    assert all(m["supply"] is None and m["gap"] is None for m in h200["months"])
    assert h200["months"][0]["demand"]["p50"] == 4                                 # alpha's share only, not beta's 8
    assert "supply" in {g["source"] for g in f["data_gaps"]}
    # The organisation admin sees both projects and the supply.
    full = fc_get(client, project_id=a["id"]).json()
    assert full["scope"] == "organisation" and {i["name"] for i in full["items"]} == {"mine", "theirs"}
    assert next(s for s in full["series"] if s["gpu_type"] == "H200")["months"][0]["demand"]["p50"] == 12


def test_forecast_move_and_release(client, clock):
    _, a, b = setup_bank(client, {"H200": 8, "H100": 32})
    add(client, a, name="big-train", stage="proposed", gpu_count=20, start_month=month(1), duration_months=1)
    f = fc_get(client).json()
    move = next(r for r in f["recommendations"] if r["kind"] == "move")
    assert move["title"] == "Move big-train from H200 to H100"
    assert move["draft"]["form"] == "demand" and move["draft"]["fields"]["gpu_type"] == "H100"
    # A reservation above the P50 demand in every month is idle.
    assert client.post("/v1/platform/reservations", json={"gpu_type": "H100", "gpus": 4, "months": 12}, headers=ADMIN).status_code == 201
    f = fc_get(client).json()
    rel = next(r for r in f["recommendations"] if r["id"] == "release-reserved-h100")
    assert rel["numbers"]["gpus"] == 4 and rel["kind"] == "release"


def test_forecast_changes_nothing(client):
    _, a, _ = setup_bank(client, {"H200": 32})
    add(client, a)
    from app.db import Base, SessionLocal
    def dump():
        with SessionLocal() as s:
            return {t.name: [tuple(r) for r in s.execute(t.select()).all()] for t in Base.metadata.sorted_tables}
    before = dump()
    assert fc_get(client).status_code == 200
    assert dump() == before


# ------------------------------------------------------------------ the assistant's capacity-forecast workflow

def test_assistant_capacity_forecast_workflow(client, clock):
    _, a, b = setup_bank(client, {"H200": 16, "H100": 16})
    clock.t = datetime.now(timezone.utc).timestamp() - 86400
    assert client.post("/v1/platform/clusters", params=q(a), json={"name": "alpha-k8s", "shape": "k8s-h200-small"}, headers=ADMIN).status_code == 201
    clock.t = datetime.now(timezone.utc).timestamp()
    item = add(client, a, name="expansion", kind="inference", stage="approved", start_month=month(1)).json()
    add(client, b, name="retrain", stage="proposed", gpu_count=16, start_month=month(2), duration_months=1)
    body = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "Will we have enough H200s for the projects in the pipeline?"},
                       headers=ADMIN).json()
    assert body["workflow_id"] == "capacity-forecast" and body["parameters"]["gpu_type"] == "H200"
    st = {s["id"]: s for s in body["steps"]}
    assert [s["id"] for s in body["steps"]] == ["pipeline", "pipeline-confirm", "forecast", "forecast-action", "forecast-commit", "forecast-review"]
    assert st["pipeline"]["status"] == st["pipeline-confirm"]["status"] == st["forecast"]["status"] == "done"
    assert "H200" in st["forecast"]["reason"] and "7 more GPUs needed" in st["forecast"]["reason"]
    assert st["forecast-action"]["status"] == "next" and body["decision"]["step_id"] == "forecast-action"
    opts = body["options"]
    assert [o["id"] for o in opts][:2] == ["raise-quota-h200", "reserve-h200"]
    assert [o["recommended"] for o in opts].count(True) == 1 and opts[0]["recommended"]
    assert opts[1]["draft"]["form"] == "reservation" and opts[1]["draft"]["fields"]["start_month"] == month(1)
    assert any(i["id"] == "forecast-h200" for i in body["insights"])
    assert "forecast" in [c["id"] for c in body["citations"]]
    # Cost review mentions the forecast's shortfall too.
    cr = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "review", "workflow_id": "cost-review"}, headers=ADMIN).json()
    assert any(i["id"] == "forecast-h200" for i in cr["insights"])
    # After the reservation is made from the draft, the action step is done and commit is next.
    assert client.post("/v1/platform/reservations", json=opts[1]["draft"]["fields"], headers=ADMIN).status_code == 201
    body = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "plan GPUs", "workflow_id": "capacity-forecast"},
                       headers=ADMIN).json()
    st = {s["id"]: s for s in body["steps"]}
    assert st["forecast-action"]["status"] == "done" and "quota needs raising" in st["forecast-action"]["reason"]
    assert st["forecast-commit"]["status"] == "next" and "expansion" in st["forecast-commit"]["reason"]
    client.patch(f"/v1/projects/{a['id']}/capacity-demand/{item['id']}", json={"stage": "committed"}, headers=ADMIN)
    body = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "plan GPUs", "workflow_id": "capacity-forecast"},
                       headers=ADMIN).json()
    assert {s["id"]: s["status"] for s in body["steps"]}["forecast-commit"] == "done"
    # A developer: the admin steps are blocked and the forecast is a data gap.
    dev = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "We need to plan GPUs for next quarter"}, headers=DEV).json()
    st = {s["id"]: s for s in dev["steps"]}
    assert st["forecast"]["status"] == "blocked" and st["pipeline"]["status"] == "done"


# ------------------------------------------------------------------ capacity still provisioning

def _forecast_at(t: float, **kw) -> dict:
    """The forecast as an organisation admin sees it, with the clock at `t` (the mock clusters and metering share it)."""
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(email="admin@harbourbank.test").one()
        return fc.build(s, user, now=datetime.fromtimestamp(t, timezone.utc), **kw)


def test_provisioning_cluster_counts_in_the_run_rate_and_does_not_move_when_ready(client, clock):
    _, a, b = setup_bank(client, {"H200": 16, "H100": 16})
    clock.t = datetime.now(timezone.utc).timestamp()
    r = client.post("/v1/platform/clusters", params=q(a), json={"name": "alpha-k8s", "shape": "k8s-h200-small"}, headers=ADMIN)
    assert r.status_code == 201 and r.json()["status"] == "provisioning"
    add(client, b, name="retrain", stage="proposed", gpu_count=16, start_month=month(2), duration_months=1)
    at_load = _forecast_at(clock.t)
    # Nothing is metered yet, but the 8 GPUs ordered are committed spend: they are the run rate.
    assert [(p["name"], p["gpus"], p["status"], p["project"]) for p in at_load["provisioning"]] == [("alpha-k8s", 8.0, "provisioning", "alpha")]
    alpha = next(p for p in at_load["projects"] if p["project"] == "alpha")
    assert alpha["baseline"] == {"H200": 8}
    assert any("includes 8 GPUs still provisioning" in x and "alpha-k8s" in x for x in at_load["assumptions"])
    assert "still provisioning" in at_load["method"]["baseline"]
    # 30 minutes on, the cluster is ready and metered: the same forecast, without the provisioning note.
    clock.t += 1800
    assert client.get(f"/v1/platform/clusters/{r.json()['id']}", params=q(a), headers=ADMIN).json()["status"] == "ready"
    later = _forecast_at(clock.t)
    assert later["provisioning"] == [] and not any("still provisioning" in x for x in later["assumptions"])
    pick = lambda f: ([(s["gpu_type"], [(m["demand"]["p50"], m["demand"]["p90"], m["status"]) for m in s["months"]]) for s in f["series"]],
                      [(s["gpu_type"], s["first_month"], s["peak_gap"], s["gpus_needed"]) for s in f["shortfalls"]],
                      [(x["id"], x["title"], x["cost"]["amount"]) for x in f["recommendations"]])
    assert pick(at_load) == pick(later)
    h200 = next(x for x in at_load["series"] if x["gpu_type"] == "H200")["months"]
    assert [m["demand"]["baseline"] for m in h200[:3]] == [8.0, 8.0, 8.0]
    assert h200[2]["demand"]["p90"] == 24.0           # 8 provisioning + the retraining range, against a quota of 16


def test_provisioning_capacity_is_tenant_isolated(client, clock):
    from .platform_util import order
    setup_bank(client, {"H200": 32})
    clock.t = datetime.now(timezone.utc).timestamp()
    _, nw = order(client, skus=("k8s-h200-node",), services=("k8s",))
    p = new_project(client, nw, name="nw-lab", services=("k8s",), quota=8)
    assert client.post("/v1/platform/clusters", params=q(p), json={"name": "nw-k8s", "shape": "k8s-h200-small"}, headers=nw).status_code == 201
    mine = fc_get(client).json()
    assert mine["provisioning"] == [] and all("nw-k8s" not in x for x in mine["assumptions"])
    theirs = fc_get(client, headers=nw).json()
    assert [x["name"] for x in theirs["provisioning"]] == ["nw-k8s"]


def test_assistant_pipeline_step_counts_every_project_the_forecast_covers(client):
    """The capacity workflow runs the organisation forecast for an admin: its pipeline step says so, with this project's share."""
    _, a, b = setup_bank(client, {"H200": 32})
    add(client, a, name="a1", stage="approved")
    add(client, b, name="b1", stage="proposed")
    add(client, b, name="b2", stage="idea")
    r = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "We need to plan GPUs for next quarter"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    pipe = next(s for s in r.json()["steps"] if s["id"] == "pipeline")
    assert pipe["reason"] == ("3 demand items across 2 projects (1 in this project; 1 idea, 1 proposed, 1 approved). "
                              "The forecast covers all of them.")
    # A developer's forecast is the project's own: the step counts only that.
    r = client.post("/v1/assistant/plan", json={"project_id": a["id"], "intent": "We need to plan GPUs for next quarter"}, headers=DEV)
    pipe = next(s for s in r.json()["steps"] if s["id"] == "pipeline")
    assert "across" not in pipe["reason"]
