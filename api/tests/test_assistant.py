"""Platform assistant (docs/ASSISTANT.md): plans grounded in project state and platform data, options with citations and
prices from the BillingAdapter, no mutation, tenant isolation, the intent never stored or logged, and the gateway
adapter's schema check and fallback."""
import base64
import json
import logging
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import MetaData, select

from app import config, models
from app.db import SessionLocal, engine
from app.products.assistant import adapters as aa, planner
from app.products.platform.adapters import get_platform_billing

from .conftest import ADMIN, APP, DEV, OTHER, as_user
from .platform_util import OPERATOR, bank_project, clock, get_cluster, make_cluster, order, q  # noqa: F401
from .workloads_support import lab  # noqa: F401

RISK_INTENT = "I'm onboarding my risk data into the clusters"


def risk_project(client, clock=None):
    """A Harbour Bank project like the seeded risk-models: a Kubernetes cluster and a confidential dataset not uploaded yet."""
    org = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    r = client.put(f"/v1/internal/platform/organisations/{org}/quotas", json={"quotas": {"H200": 32, "H100": 16}}, headers=OPERATOR)
    assert r.status_code == 200, r.text
    p = bank_project(client, services=("k8s", "slurm", "gpu_instances", "models", "jobs"), name="risk-models", quota=20)
    c = make_cluster(client, p, name="risk-batch")
    if clock is not None:
        clock.t += 120
        assert get_cluster(client, p, c)["status"] == "ready"
    r = client.post("/v1/datasets", params=q(p), json={"name": "risk-features-2026q3", "classification": "confidential"}, headers=ADMIN)
    assert r.status_code == 201, r.text
    return p


def plan(client, p, intent=RISK_INTENT, headers=ADMIN, page="", **extra):
    r = client.post("/v1/assistant/plan", json={"project_id": p["id"], "intent": intent, "page": page, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def step(body, sid):
    return next(s for s in body["steps"] if s["id"] == sid)


def decode(token: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))


def dump_tables(skip=("audit_log",)) -> dict:
    meta = MetaData()
    meta.reflect(engine)
    out = {}
    with engine.connect() as c:
        for t in meta.sorted_tables:
            if t.name in skip:
                continue
            out[t.name] = sorted(json.dumps(dict(r._mapping), default=str, sort_keys=True) for r in c.execute(t.select()))
    return out


# ------------------------------------------------------------------ catalogue

def test_catalogue_has_the_seven_workflows_and_matches_the_artifact(client):
    r = client.get("/v1/assistant/workflows", headers=DEV)
    assert r.status_code == 200
    ids = [w["id"] for w in r.json()["workflows"]]
    assert ids == ["onboard-data", "fine-tune-deploy", "deploy-endpoint", "sovereign-cluster", "gateway-setup", "cost-review",
                   "capacity-forecast"]
    assert len(r.json()["suggested_prompts"]) == 7
    here = Path(planner.__file__).parent / "catalogue.json"
    artifact = Path(__file__).resolve().parents[2] / "web/artifact/api/data/assistant.json"
    assert artifact.read_text() == here.read_text(), "copy api/app/products/assistant/catalogue.json to the artifact"


@pytest.mark.parametrize("text,wid", [
    (RISK_INTENT, "onboard-data"),
    ("deploy our fine-tuned support model cheaply", "fine-tune-deploy"),
    ("we need a sovereign training cluster for 3 months", "sovereign-cluster"),
    ("set up keys, budgets and guardrails on the gateway", "gateway-setup"),
    ("deploy a model endpoint with a latency SLO", "deploy-endpoint"),
    ("where are we wasting GPU money", "cost-review"),
    ("We need to plan GPUs for next quarter", "capacity-forecast"),
    ("Will we have enough H200s for the projects in the pipeline?", "capacity-forecast"),
    ("reserve 16 H100 GPUs for 6 months", "sovereign-cluster"),
])
def test_intent_classification(text, wid):
    assert planner.classify(text, "")[0] == wid


def test_parameters_are_structured():
    p = planner.parameters("we need a sovereign training cluster for 3 months on 16 H200 GPUs, cheaply, with Slurm")
    assert p == {"months": 3, "gpus": 16, "gpu_type": "H200", "prefer_cost": True, "sovereign": True, "scheduler": "slurm"}


# ------------------------------------------------------------------ grounding

def test_risk_data_plan_is_grounded_in_project_state(client, clock):
    p = risk_project(client, clock)
    body = plan(client, p)
    assert body["workflow_id"] == "onboard-data" and body["planner"] == "mock"
    assert [s["id"] for s in body["steps"]] == ["region", "capacity", "compute", "data", "first-job", "evidence"]
    assert step(body, "compute")["status"] == "done" and "risk-batch" in step(body, "compute")["reason"]
    assert step(body, "region")["status"] == "next" and body["current_step"] == "region"
    assert "risk-features-2026q3 (confidential)" in step(body, "data")["reason"]
    assert body["position"]["text"].startswith("You are on step 1 of 6")
    # The residency decision: sovereign is recommended because a dataset is classified confidential.
    assert body["decision"]["step_id"] == "region"
    opts = {o["id"]: o for o in body["options"]}
    assert opts["sovereign"]["recommended"] and not opts["shared"]["recommended"]
    assert "confidential" in opts["sovereign"]["why"]
    cited = {c["id"] for c in body["citations"]}
    for o in body["options"]:
        assert o["citations"] and set(o["citations"]) <= cited
        assert o["risk"]["level"] in ("low", "medium", "high") and o["tradeoffs"]
    assert {"regions", "sovereignty", "datasets"} <= cited
    for c in body["citations"]:
        assert c["resource"].startswith("/v1/")
    # Each step's draft is a URL-safe token with the form fields only.
    href = step(body, "region")["href"]
    token = href.split("draft=")[1]
    d = decode(token)
    assert d["f"] == "sovereignty" and d["d"]["sovereign"] is True and "risk" not in json.dumps(d).lower()


def test_capacity_prices_come_from_the_billing_adapter(client, clock):
    p = risk_project(client, clock)
    org = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    body = plan(client, p, intent="reserve H200 GPUs for 3 months for the risk data onboarding")
    opts = {o["id"]: o for o in step(body, "capacity")["options"]}
    billing = get_platform_billing()
    reserved = billing.price_for(org, "gpu.H200.instance_reserved").unit_price
    assert Decimal(opts["reserve"]["cost"]["amount"]) == (reserved * 8 * 730 * 3).quantize(Decimal("0.01"))
    assert opts["reserve"]["cost"]["sku"] == "gpu.H200.instance_reserved"
    # Asking to reserve is not enough: the project used almost no GPU time, so the rule keeps it on demand.
    assert not opts["reserve"]["recommended"] and opts["on-demand"]["recommended"]
    assert {"prices", "catalogue", "capacity"} <= set(opts["reserve"]["citations"])
    # A contract price set in the billing platform changes the option at once: nothing is hard-coded.
    billing.set_contract_price(org, "gpu.H200.instance_reserved", Decimal("1.50"))
    opts = {o["id"]: o for o in step(plan(client, p, intent="reserve H200 GPUs for 3 months"), "capacity")["options"]}
    assert Decimal(opts["reserve"]["cost"]["amount"]) == Decimal("1.50") * 8 * 730 * 3
    assert "1.50" in opts["reserve"]["cost"]["basis"]
    # Quota headroom comes from GET /v1/platform/capacity: 8 H200 held by risk-batch of a 32 quota.
    assert "quota is 32; 8 are held, so 24 more fit" in opts["reserve"]["why"]


def fake_usage(monkeypatch, gpu_hours):
    """The metering tool answers with a fixed 30-day total (the planner reads it through ToolBox.usage)."""
    from app.products.assistant.tools import ToolBox
    monkeypatch.setattr(ToolBox, "usage", lambda self: (self.cite("usage"), {
        "totals": {"gpu_hours": gpu_hours, "tokens": 0, "amount": None}, "currency": "USD", "billing_mode": "payg", "data_as_of": None})[1])


def test_capacity_recommendation_follows_the_expected_spend(client, clock, monkeypatch):
    """Reserve only when the 30-day use, projected over the term, would cost more on demand than the reservation
    commits to. The why gives the rule and the deciding numbers, and says what is assumed."""
    p = risk_project(client, clock)
    # Little GPU time (as on the seeded risk-models): 792 GPU-hours a month is about 2,409 over 3 months.
    fake_usage(monkeypatch, 792.0)
    body = plan(client, p)
    cap = step(body, "capacity")
    opts = {o["id"]: o for o in cap["options"]}
    assert [o["id"] for o in cap["options"] if o["recommended"]] == ["on-demand"]
    why = opts["on-demand"]["why"]
    assert why.count("Rule: reserve when the use you expect would cost more on demand than the reservation commits you to") == 1
    assert "used 792 GPU-hours in the last 30 days, about 2,409 over 3 months" in why
    assert "8,431.50 USD on demand against 49,056.00 USD committed" in why
    assert "pays off from 14,016 of them (80% of the term" in why and "So staying on demand costs less." in why
    assert "The GPU count (8) and term (3 months) are assumed" in why
    # On demand is priced for the expected use; the full-term figure stays in the basis.
    assert Decimal(opts["on-demand"]["cost"]["amount"]) == Decimal("8431.50")
    assert "61,320.00 USD" in opts["on-demand"]["cost"]["basis"] and "at your use" in opts["on-demand"]["cost"]["unit"]
    assert Decimal(opts["reserve"]["cost"]["amount"]) == Decimal("49056.00")
    # The recommended option needs no form, so Go to step suggests no values (docs/TEST-SCENARIO.md D4 step 7).
    assert cap["draft"] == {"form": "reservation", "fields": {}}
    # Steady use: 5,000 GPU-hours a month is about 15,208 over 3 months, past the 14,016 break-even. Reserve.
    fake_usage(monkeypatch, 5000.0)
    cap = step(plan(client, p), "capacity")
    rec = next(o for o in cap["options"] if o["recommended"])
    assert rec["id"] == "reserve" and "So reserving costs less." in rec["why"] and "53,228.00 USD on demand" in rec["why"]
    assert decode(cap["href"].split("draft=")[1])["d"] == {"region": "au-syd-1", "gpu_type": "H200", "gpus": 8, "months": 3}
    # Named GPU count and term: nothing is said to be assumed.
    cap = step(plan(client, p, intent="reserve 4 H200 GPUs for 2 months for the risk data"), "capacity")
    assert all("assumed" not in o["why"] for o in cap["options"])
    # Cost first and no GPU type named: the cheaper on-demand GPU meets the need.
    fake_usage(monkeypatch, 100.0)
    cap = step(plan(client, p, intent="onboard the risk data cheaply"), "capacity")
    assert [o["id"] for o in cap["options"] if o["recommended"]] == ["on-demand-alt"]
    cap = step(plan(client, p, intent="onboard the risk data cheaply on H200"), "capacity")
    assert [o["id"] for o in cap["options"] if o["recommended"]] == ["on-demand"]


def test_capacity_rule_respects_the_quota(client, clock, monkeypatch):
    p = risk_project(client, clock)
    fake_usage(monkeypatch, 20000.0)
    cap = step(plan(client, p, intent="reserve 30 H200 GPUs for the risk data"), "capacity")
    opts = {o["id"]: o for o in cap["options"]}
    assert not opts["reserve"]["recommended"] and opts["reserve"]["risk"]["level"] == "high"
    assert "does not fit the quota" in opts["on-demand"]["why"]


def test_contract_billing_shows_no_amounts(client, clock):
    p = risk_project(client, clock)
    with SessionLocal() as s:
        org = s.scalar(select(models.Organisation).where(models.Organisation.name == "Harbour Bank"))
        org.billing_mode = "contract"
        s.commit()
    body = plan(client, p, intent="reserve GPUs for 3 months")
    for o in step(body, "capacity")["options"]:
        assert o["cost"]["amount"] is None and "contract" in o["cost"]["basis"]


def test_scheduler_options_reuse_an_idle_cluster(client, clock):
    p = risk_project(client, clock)
    body = plan(client, p, intent="we need a sovereign training cluster for 3 months")
    assert body["workflow_id"] == "sovereign-cluster" and body["parameters"]["months"] == 3
    compute = step(body, "compute")
    # compute is done (risk-batch is ready): it stays done, and its options stay visible for review, reusing it first.
    assert compute["status"] == "done" and compute["draft"] is None and "draft=" not in compute["href"]
    opts = compute["options"]
    assert [o["id"] for o in opts] == ["reuse", "slurm", "kubernetes"]
    assert opts[0]["in_place"] == "already in place: risk-batch" and opts[0]["recommended"] and opts[0]["title"].startswith("Reuse risk-batch")
    assert not any(o["recommended"] for o in opts[1:]) and all(o["in_place"] is None for o in opts[1:])
    assert opts[1]["draft"]["form"] == "cluster"          # a new cluster can still be created from here
    assert body["decision"]["step_id"] != "compute"       # the plan's open decision is never a done step
    a = client.post("/v1/assistant/ask", json={"project_id": p["id"], "question": "which option should I pick?", "workflow_id": "sovereign-cluster",
                                                "step_id": "compute", "parameters": body["parameters"]}, headers=ADMIN).json()
    assert a["answer"].startswith("Step 3, choose the cluster and scheduler, is already done (already in place: risk-batch). I suggest keeping it")
    r = client.post("/v1/assistant/ask", json={"project_id": p["id"], "question": "which option should I pick?", "workflow_id": "sovereign-cluster",
                                                "step_id": "capacity", "parameters": body["parameters"]}, headers=ADMIN)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["kind"] == "choose" and a["step_id"] == "capacity" and "Reserve 8 x H200 for 3 months" in a["answer"]
    assert a["answer"].startswith("For step 2, hold the GPU capacity, I suggest ") and "?" not in a["answer"]
    assert "49,056.00 USD for 3 months" in a["answer"]            # amounts as the cards show them
    # Only the sources the answer uses: those of the options it names, not every tool the plan read.
    used = {c for o in a["options"] for c in o["citations"]}
    assert a["options"] and {c["id"] for c in a["citations"]} == used and "journeys" not in used


def test_missing_data_is_said_not_guessed(client):
    p = bank_project(client, services=("k8s",), name="bare")
    body = plan(client, p, headers=DEV)
    cap = step(body, "capacity")
    assert cap["status"] == "blocked" and "organisation admin" in cap["reason"]
    data = step(body, "data")
    assert data["status"] == "blocked" and "Models is not enabled" in data["reason"]
    gaps = {g["source"] for g in body["data_gaps"]}
    assert "datasets" in gaps


def test_fine_tune_method_options_are_priced_by_the_estimate(client):
    p = bank_project(client, services=("models", "inference"), name="ft")
    d = client.post("/v1/datasets", params=q(p), json={"name": "chats"}, headers=ADMIN).json()
    rows = "\n".join(json.dumps({"messages": [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]}) for i in range(30))
    u = httpx.URL(d["upload"]["url"])
    assert client.put(u.path, params=dict(u.params), content=rows.encode()).status_code in (200, 201, 204)
    assert client.post(f"/v1/datasets/{d['id']}/complete", params=q(p), headers=ADMIN).json()["status"] == "ready"
    body = plan(client, p, intent="fine-tune a model on our chats cheaply")
    launch = step(body, "launch")
    assert launch["status"] == "next"
    opts = {o["id"]: o for o in launch["options"]}
    est = client.post("/v1/workloads/fine-tunes/estimate", params=q(p), headers=ADMIN, json={
        "base_model_version_id": planner_version(client, p),
        "dataset_id": d["id"], "method": "lora", "gpu_type": "H200"}).json()
    assert Decimal(opts["lora"]["cost"]["amount"]) == Decimal(str(est["estimate"]["total"]))
    assert "estimate" in opts["lora"]["citations"]
    cheapest = min(opts.values(), key=lambda o: Decimal(o["cost"]["amount"]) if o["cost"]["amount"] else Decimal(10 ** 9))
    assert cheapest["recommended"]


def planner_version(client, p):
    items = client.get("/v1/models", params=q(p, source="catalogue", limit=100), headers=ADMIN).json()["items"]
    return next(m["latest_version"]["id"] for m in items if m["name"] == "qwen2.5-7b-instruct")


# ------------------------------------------------------------------ safety

def test_assistant_routes_never_change_state(client, clock):
    p = risk_project(client, clock)
    before = dump_tables()
    with SessionLocal() as s:
        n0 = len(list(s.scalars(select(models.AuditLog))))
    for intent in (RISK_INTENT, "deploy our fine-tuned support model cheaply", "we need a sovereign training cluster for 3 months",
                   "set up keys and budgets on the gateway", "deploy an endpoint with SLOs", "review our costs"):
        plan(client, p, intent=intent, page="/clusters")
    for question in ("what does this page do?", "which option should I pick?", "how much will it cost?", "where am I?"):
        assert client.post("/v1/assistant/ask", json={"project_id": p["id"], "question": question, "page": "/capacity?tab=quotas",
                                                       "workflow_id": "onboard-data"}, headers=ADMIN).status_code == 200
    assert dump_tables() == before
    with SessionLocal() as s:
        rows = list(s.scalars(select(models.AuditLog).order_by(models.AuditLog.at)))
    new = rows[n0:]
    assert len(new) == 6 and {r.action for r in new} == {"assistant.plan"}
    assert all(set(r.detail) == {"workflow_id", "step_count"} for r in new)


def test_intent_is_never_stored_or_logged(client, clock, caplog):
    p = risk_project(client, clock)
    marker = "zebra-ledger-4471"
    caplog.set_level(logging.DEBUG)
    body = plan(client, p, intent=f"I'm onboarding my risk data into the clusters, codename {marker}")
    assert marker not in json.dumps(body)
    a = client.post("/v1/assistant/ask", json={"project_id": p["id"], "question": f"what does this page do for {marker}?", "page": "/data"},
                    headers=ADMIN)
    assert a.status_code == 200 and marker not in a.text
    assert marker not in caplog.text
    assert "assistant.plan workflow_id=onboard-data" in caplog.text
    tables = dump_tables(skip=())
    assert marker not in json.dumps(tables)


def test_tenant_isolation(client, clock):
    p = risk_project(client, clock)
    # Another organisation cannot plan on this project, nor learn it exists.
    r = client.post("/v1/assistant/plan", json={"project_id": p["id"], "intent": RISK_INTENT}, headers=OTHER)
    assert r.status_code == 404
    first = plan(client, p)
    # Another tenant with its own sovereign policy, restricted data, a reservation and a cluster changes nothing here.
    _, nw = order(client, skus=("k8s-h200-node",), services=("k8s", "models"), quota=32)
    other = client.post("/v1/projects", json={"name": "nw-risk", "gpu_quota": 8, "services": ["k8s", "models"]}, headers=nw).json()
    assert client.post("/v1/datasets", params=q(other), json={"name": "secret-ledger", "classification": "restricted"}, headers=nw).status_code == 201
    assert client.post("/v1/platform/reservations", json={"gpu_type": "H200", "gpus": 8, "months": 6}, headers=nw).status_code == 201
    assert client.put(f"/v1/platform/projects/{other['id']}/sovereignty", json={"sovereign": True}, headers=nw).status_code == 200
    make_cluster(client, other, headers=nw, name="nw-batch")
    second = plan(client, p)
    assert json.dumps(second, sort_keys=True) == json.dumps(first, sort_keys=True)
    assert "secret-ledger" not in json.dumps(second) and "nw-" not in json.dumps(second)
    # And the other tenant's plan sees its own data only.
    theirs = plan(client, other, headers=nw)
    assert "risk-features" not in json.dumps(theirs) and "risk-batch" not in json.dumps(theirs)
    assert step(theirs, "region")["status"] == "done"


def test_permissions_follow_the_caller(client, clock):
    p = risk_project(client, clock)
    dev = plan(client, p, headers=DEV)
    assert step(dev, "region")["status"] == "blocked" and step(dev, "capacity")["status"] == "blocked"
    assert any(g["source"] == "capacity" for g in dev["data_gaps"])
    assert client.post("/v1/assistant/plan", json={"project_id": p["id"], "intent": "x"}, headers=APP).status_code == 404
    assert client.post("/v1/assistant/plan", json={"project_id": p["id"], "intent": "x"}, headers=as_user("nobody@nowhere.test")).status_code == 401


def test_rate_limited_like_other_routes(client, monkeypatch):
    p = bank_project(client, services=("k8s",), name="rl")
    monkeypatch.setattr(config, "RATE_LIMIT_USER_BURST", 2)
    monkeypatch.setattr(config, "RATE_LIMIT_USER_PER_MINUTE", 1)
    from app import ratelimit
    ratelimit.limiter.reset()
    codes = [client.post("/v1/assistant/plan", json={"project_id": p["id"], "intent": "costs"}, headers=DEV).status_code for _ in range(4)]
    assert 429 in codes


def test_ask_explains_the_page_and_the_progress(client, clock):
    p = risk_project(client, clock)
    ask = lambda question, page: client.post("/v1/assistant/ask", json={"project_id": p["id"], "question": question, "page": page,
                                                                         "workflow_id": "onboard-data"}, headers=ADMIN).json()
    a = ask("what does this page do?", "/clusters?tab=kubernetes")
    assert a["kind"] == "page" and a["answer"].startswith("This is Clusters. ") and "step 3 of 6, choose the cluster and scheduler, which is done." in a["answer"]
    assert "Here you can create a cluster; scale, upgrade or fail over a cluster; or launch a GPU instance." in a["answer"]
    assert [c["id"] for c in a["citations"]] == ["clusters"]
    a = ask("where am I?", "")
    assert a["kind"] == "progress" and a["answer"].startswith("You are on step 1 of 6")
    assert "Go to Capacity · regions to do it: make the project sovereign" in a["answer"]
    assert [c["id"] for c in a["citations"]] == ["journeys", "sovereignty"]
    a = ask("how much will it cost?", "/capacity?tab=quotas")
    assert a["kind"] == "cost" and a["answer"].startswith("Here is what each option for step 2, hold the GPU capacity, costs. ")
    assert "Reserve 8 x H200 for 3 months: 49,056.00 USD for 3 months." in a["answer"] and "?:" not in a["answer"]
    assert {c["id"] for c in a["citations"]} == {c for o in a["options"] for c in o["citations"]}
    a = ask("how much will it cost?", "/data?tab=datasets")
    assert a["answer"].startswith("No option for step 4, bring the data in, has a price: storage is not priced")
    assert [c["id"] for c in a["citations"]] == ["datasets"]


def test_data_step_finishes_the_waiting_dataset_first(client, clock):
    """A dataset registered and waiting for its file: finishing its upload comes first; a new dataset is second."""
    p = risk_project(client, clock)
    ds = client.get("/v1/datasets", params=q(p), headers=ADMIN).json()["items"][0]
    data = step(plan(client, p), "data")
    ids = [o["id"] for o in data["options"]]
    assert ids == ["complete", "vast", "upload"]
    first = data["options"][0]
    assert first["recommended"] and first["title"] == "Finish the upload of risk-features-2026q3" and ds["uri"] in first["why"]
    assert first["draft"] == {"form": "dataset", "fields": {"mode": "complete", "dataset_id": ds["id"], "name": "risk-features-2026q3",
                                                            "uri": ds["uri"]}}
    assert data["options"][1]["title"].startswith("Register a new dataset") and not data["options"][1]["recommended"]
    assert decode(data["href"].split("draft=")[1])["d"]["mode"] == "complete"
    # Once nothing is waiting, registering from object storage is recommended again.
    other = bank_project(client, services=("models", "k8s"), name="fresh-data", quota=0)
    opts = step(plan(client, other), "data")["options"]
    assert [o["id"] for o in opts] == ["vast", "upload"] and opts[0]["recommended"]


def test_wording_plurals_and_citation_labels(client, clock):
    p = risk_project(client, clock)
    body = plan(client, p)
    assert body["summary"].startswith("Onboard data to the clusters: 1 of 6 steps is done.")
    assert step(body, "capacity")["options"][0]["why"].count("8 are held, so 24 more fit") == 1
    # A citation label holds no comma, so a list of sources reads as one link per source.
    from app.products.assistant.tools import CITATIONS
    assert all("," not in label for label, _, _ in CITATIONS.values())
    # Every step names the sources its status was read from.
    assert step(body, "compute")["citations"] == ["clusters"] and step(body, "first-job")["citations"] == ["journeys"]


def test_xid_errors_are_a_critical_insight(client, clock):
    from app.adapters.telemetry import get_telemetry
    p = risk_project(client, clock)
    cluster = client.get("/v1/platform/clusters", params=q(p), headers=ADMIN).json()["items"][0]
    get_telemetry().set_profile(cluster["id"], xid=2)
    body = plan(client, p)
    crit = [i for i in body["insights"] if i["severity"] == "critical"]
    assert crit and "Xid" in crit[0]["text"] and crit[0]["citations"] == ["utilisation"]


def test_dataset_classification(client):
    p = bank_project(client, services=("models",), name="cls")
    d = client.post("/v1/datasets", params=q(p), json={"name": "a"}, headers=ADMIN)
    assert d.status_code == 422      # name too short
    d = client.post("/v1/datasets", params=q(p), json={"name": "plain"}, headers=ADMIN).json()
    assert d["classification"] == "internal"
    assert client.post("/v1/datasets", params=q(p), json={"name": "bad", "classification": "secret"}, headers=ADMIN).status_code == 422


# ------------------------------------------------------------------ gateway adapter

class FakeGateway:
    """Plays the platform's OpenAI-compatible gateway: replies from a script, records the requests."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0)
        if isinstance(reply, int):
            return httpx.Response(reply, json={"error": "boom"})
        return httpx.Response(200, json={"choices": [{"message": reply}]})


def tool_call(name, args):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function",
                                                                    "function": {"name": name, "arguments": json.dumps(args)}}]}


def final(obj):
    return {"role": "assistant", "content": json.dumps(obj)}


def use_gateway(fake, key="test-key"):
    aa.set_assistant(aa.GatewayAssistant(transport=httpx.MockTransport(fake), api_key=key))


def test_gateway_adapter_classifies_with_read_only_tools(client, clock, caplog):
    p = risk_project(client, clock)
    fake = FakeGateway([tool_call("get_prices", {"skus": ["gpu.H200.instance_reserved"]}),
                        final({"workflow_id": "sovereign-cluster", "summary": "Reserve H200 at 2.80 USD per GPU-hour, then create the cluster."})])
    use_gateway(fake)
    caplog.set_level(logging.DEBUG)
    body = plan(client, p, intent="something only the model understands")
    assert body["planner"] == "gateway" and body["fallback"] is None and body["workflow_id"] == "sovereign-cluster"
    assert body["summary"].startswith("Reserve H200 at 2.80")
    tools = {t["function"]["name"] for t in fake.requests[0]["tools"]}
    assert tools == {"list_quotas", "get_capacity", "get_prices", "get_usage", "list_datasets", "list_clusters", "get_measures", "get_slo"}
    assert fake.requests[1]["messages"][-1]["role"] == "tool" and "2.80" in fake.requests[1]["messages"][-1]["content"]
    assert "something only the model understands" not in caplog.text and "the cluster" not in caplog.text


@pytest.mark.parametrize("replies,code", [
    ([final({"workflow_id": "sovereign-cluster", "summary": "Reserve at 9.99 USD per GPU-hour."})], "invented_number"),
    ([final({"workflow_id": "sovereign-cluster", "summary": "ok", "extra": 1})], "schema"),
    ([final({"workflow_id": "launch-rockets", "summary": "ok"})], "unknown_workflow"),
    ([{"role": "assistant", "content": "not json"}], "not_json"),
    ([500], "http_500"),
    ([tool_call("delete_cluster", {})], "unknown_tool"),
    ([tool_call("get_usage", {})] * 6, "too_many_rounds"),
])
def test_gateway_adapter_falls_back_to_the_mock(client, replies, code):
    p = bank_project(client, services=("k8s", "models"), name="gw")
    use_gateway(FakeGateway(replies))
    body = plan(client, p)
    assert body["planner"] == "mock" and body["fallback"] == code and body["workflow_id"] == "onboard-data"


def test_gateway_adapter_without_a_key_falls_back(client):
    p = bank_project(client, services=("k8s",), name="nokey")
    use_gateway(FakeGateway([]), key="")
    assert plan(client, p)["fallback"] == "no_key"


def test_gateway_ask_words_the_answer(client, clock):
    p = risk_project(client, clock)
    use_gateway(FakeGateway([final({"kind": "progress", "answer": "You are on step 1 of 6: decide where the data may live."})]))
    a = client.post("/v1/assistant/ask", json={"project_id": p["id"], "question": "status?", "workflow_id": "onboard-data"}, headers=ADMIN).json()
    assert a["planner"] == "gateway" and a["answer"].startswith("You are on step 1 of 6")


def test_console_replans_a_chosen_workflow_without_the_model(client, clock):
    """After a commit the console re-plans the workflow it already has; the gateway adapter is not asked again."""
    p = risk_project(client, clock)
    fake = FakeGateway([])
    use_gateway(fake)
    body = plan(client, p, intent="Onboard data", workflow_id="sovereign-cluster", parameters={"months": 3})
    assert body["workflow_id"] == "sovereign-cluster" and body["matched_by"] == "chosen" and body["fallback"] is None
    assert body["parameters"]["months"] == 3 and fake.requests == []
    r = client.post("/v1/assistant/plan", json={"project_id": p["id"], "intent": "x", "workflow_id": "launch-rockets"}, headers=ADMIN)
    assert r.status_code == 422


def test_plans_read_fine_tune_measures(client, lab):
    """With a fine-tune in the project, the fine-tune and cost plans read its measures, named by the output model."""
    from .test_finetuning_api import launch
    p = lab
    launch(client, p, name="support-bot")
    assert step(plan(client, p, intent="deploy our fine-tuned support model cheaply"), "launch")["status"] == "done"
    body = plan(client, p, intent="review our costs and utilisation")
    assert "measures" in {c["id"] for c in body["citations"]}
    eff = step(body, "training-efficiency")
    assert "1 run" in eff["reason"] or "support-bot" in eff["reason"], eff
