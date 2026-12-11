"""Phase 4: evaluation and the stage machine (SPEC.md 5, 6 and 8).

Acceptance tests 3, 4, 5 and 6 and the phase "done when" are here, plus tenant isolation for evaluations (test 1).
"""
import json

import pytest

from app.adapters import evaluation as ev_adapter, serving as sv, storage as st, training as tr
from app.workers import reconciler

from .conftest import ADMIN, APP, DEV, OTHER

OPERATOR = {"X-Operator-Key": "dev-operator-key"}


class Clock:
    def __init__(self):
        self.t = 2_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def clock(client):
    c = Clock()
    tr._instance = tr.MockTraining(queued_seconds=1, running_seconds=5, clock=c)
    ev_adapter._instance = ev_adapter.MockEval(queued_seconds=1, running_seconds=3, clock=c)
    return c


def q(project):
    return {"project_id": project["id"]}


def catalogue(client, project, name="llama-3.1-8b-instruct", headers=DEV):
    items = client.get("/v1/models", params={**q(project), "source": "catalogue", "limit": 100}, headers=headers).json()["items"]
    return next(m for m in items if m["name"] == name)["latest_version"]


@pytest.fixture()
def bot(client, project):
    """An uploaded model with two candidate versions."""
    model = client.post("/v1/models", params=q(project), json={"name": "bot", "base_model": "meta-llama/Llama-3.1-8B-Instruct"},
                        headers=DEV).json()
    vs = [client.post(f"/v1/models/{model['id']}/versions", params=q(project), json={"artifact_uri": f"s3://b/v{i}"},
                      headers=DEV).json() for i in (1, 2)]
    return {"model": model, "v1": vs[0], "v2": vs[1]}


@pytest.fixture()
def endpoint(client, project):
    return client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()


def evaluate(client, project, version_id, clock, baseline=None, headers=DEV, **extra):
    body = {"model_version_id": version_id, **extra}
    if baseline:
        body["baseline_version_id"] = baseline
    r = client.post("/v1/evaluations", params=q(project), json=body, headers=headers)
    assert r.status_code == 201, r.text
    clock.t += 10
    reconciler.run_once()
    return client.get(f"/v1/evaluations/{r.json()['id']}", params=q(project), headers=headers).json()


def version(client, project, vid, headers=DEV):
    return client.get(f"/v1/model-versions/{vid}", params=q(project), headers=headers).json()


def deploy(client, project, endpoint_id, vid, headers=DEV, **body):
    return client.post(f"/v1/endpoints/{endpoint_id}/deploy", params=q(project), json={"model_version_id": vid, **body}, headers=headers)


def approve(client, project, vid, headers=ADMIN):
    return client.post(f"/v1/model-versions/{vid}/approve", params=q(project), headers=headers)


def ship(client, project, vid, clock):
    """Evaluate against the catalogue base, then approve."""
    assert evaluate(client, project, vid, clock, baseline=catalogue(client, project)["id"])["gate_passed"]
    assert approve(client, project, vid).status_code == 200


# The gate

def test_version_cannot_deploy_until_it_passes(client, project, bot, endpoint, clock):     # "done when", test 3
    v = bot["v1"]["id"]
    r = deploy(client, project, endpoint["id"], v)
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_not_approved"
    r = approve(client, project, v)
    assert r.status_code == 409 and r.json()["error"]["code"] == "eval_gate_not_passed"

    e = evaluate(client, project, v, clock, baseline=catalogue(client, project)["id"])
    assert e["status"] == "succeeded" and e["gate_passed"] is True
    assert set(e["results"]["tasks"]) == {"mmlu", "arc_challenge", "hellaswag"}
    assert all(t["delta"] == 0.02 and t["passed"] for t in e["results"]["tasks"].values())
    assert version(client, project, v)["stage"] == "candidate"          # auto_approve is off by default
    assert version(client, project, v)["lineage"]["evaluation_id"] == e["id"]
    assert deploy(client, project, endpoint["id"], v).json()["error"]["code"] == "version_not_approved"

    assert approve(client, project, v).json()["stage"] == "approved"
    assert deploy(client, project, endpoint["id"], v).status_code == 200
    assert version(client, project, v)["stage"] == "live"


def test_failing_the_gate_rejects_the_candidate(client, project, bot, endpoint, clock):
    ev_adapter.get_eval().lead = -0.05
    e = evaluate(client, project, bot["v1"]["id"], clock, baseline=catalogue(client, project)["id"])
    assert e["gate_passed"] is False and all(not t["passed"] for t in e["results"]["tasks"].values())
    assert version(client, project, bot["v1"]["id"])["stage"] == "rejected"
    r = deploy(client, project, endpoint["id"], bot["v1"]["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_not_deployable"
    assert approve(client, project, bot["v1"]["id"]).json()["error"]["code"] == "invalid_stage"


def test_allowed_regression(client, project, bot, clock):
    ev_adapter.get_eval().lead = -0.01
    e = evaluate(client, project, bot["v1"]["id"], clock, baseline=catalogue(client, project)["id"], max_regression=0.02)
    assert e["gate_passed"] is True and e["max_regression"] == 0.02


def test_harness_failure_changes_no_stage(client, project, bot, clock):
    ev_adapter.get_eval().fail_next = True
    e = evaluate(client, project, bot["v1"]["id"], clock, baseline=catalogue(client, project)["id"])
    assert e["status"] == "failed" and e["gate_passed"] is None and "crashed" in e["message"]
    assert version(client, project, bot["v1"]["id"])["stage"] == "candidate"


def test_auto_approve(client, project, bot, clock):
    client.patch(f"/v1/projects/{project['id']}", json={"auto_approve": True}, headers=ADMIN)
    evaluate(client, project, bot["v1"]["id"], clock, baseline=catalogue(client, project)["id"])
    assert version(client, project, bot["v1"]["id"])["stage"] == "approved"


def test_gate_switched_off(client, project, bot, endpoint, clock):
    r = client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    assert r.json()["settings"]["require_eval_gate"] is False
    assert deploy(client, project, endpoint["id"], bot["v1"]["id"]).status_code == 200      # a candidate deploys
    assert version(client, project, bot["v1"]["id"])["stage"] == "live"
    assert approve(client, project, bot["v2"]["id"]).json()["stage"] == "approved"           # no evaluation needed
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        reasons = [a.detail.get("reason") for a in db.query(models.AuditLog).filter_by(action="model_version.stage")]
    assert "require_eval_gate is off" in reasons


def test_default_baseline_and_errors(client, project, bot, clock):
    r = client.post("/v1/evaluations", params=q(project), json={"model_version_id": bot["v1"]["id"]}, headers=DEV)
    assert r.status_code == 422 and r.json()["error"]["code"] == "baseline_required"
    r = client.post("/v1/evaluations", params=q(project), json={"model_version_id": catalogue(client, project)["id"]}, headers=DEV)
    assert r.json()["error"]["code"] == "catalogue_version"
    r = client.post("/v1/evaluations", params=q(project),
                    json={"model_version_id": bot["v1"]["id"], "baseline_version_id": bot["v1"]["id"]}, headers=DEV)
    assert r.status_code == 422
    ship(client, project, bot["v1"]["id"], clock)
    e = evaluate(client, project, bot["v2"]["id"], clock)                 # the model's approved version is the baseline
    assert e["baseline_version_id"] == bot["v1"]["id"]


# Canary, promote and rollback

@pytest.fixture()
def canary(client, project, bot, endpoint, clock):
    for v in ("v1", "v2"):
        ship(client, project, bot[v]["id"], clock)
    assert deploy(client, project, endpoint["id"], bot["v1"]["id"]).status_code == 200
    r = deploy(client, project, endpoint["id"], bot["v2"]["id"], strategy="canary", traffic_percent=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_canary_creates_two_routes_totalling_100(client, project, bot, canary):             # test 4
    routes = {r["version"]: (r["traffic_percent"], r["role"]) for r in canary["routes"]}
    assert routes == {1: (90, "stable"), 2: (10, "canary")} and sum(p for p, _ in routes.values()) == 100
    assert canary["canary"]["canary_version_id"] == bot["v2"]["id"]
    assert (version(client, project, bot["v1"]["id"])["stage"], version(client, project, bot["v2"]["id"])["stage"]) == ("live", "canary")
    last = [c for c in sv.get_serving().calls if c[0] == "set_routes"][-1]
    assert dict(last[2]) == {bot["v1"]["id"]: 90, bot["v2"]["id"]: 10}


def test_promote(client, project, bot, canary):                                             # test 5
    r = client.post(f"/v1/endpoints/{canary['id']}/promote", params=q(project), headers=DEV).json()
    assert [(x["version"], x["traffic_percent"]) for x in r["routes"]] == [(2, 100)] and r["canary"] is None
    assert version(client, project, bot["v1"]["id"])["stage"] == "approved"
    assert version(client, project, bot["v2"]["id"])["stage"] == "live"


def test_rollback(client, project, bot, canary):                                            # test 6
    r = client.post(f"/v1/endpoints/{canary['id']}/rollback", params=q(project), headers=DEV).json()
    assert [(x["version"], x["traffic_percent"]) for x in r["routes"]] == [(1, 100)] and r["canary"] is None
    assert version(client, project, bot["v1"]["id"])["stage"] == "live"
    assert version(client, project, bot["v2"]["id"])["stage"] == "approved"
    last = [c for c in sv.get_serving().calls if c[0] == "set_routes"][-1]
    assert dict(last[2]) == {bot["v1"]["id"]: 100}


def test_canary_rules(client, project, bot, canary, clock):
    eid = canary["id"]
    r = deploy(client, project, eid, bot["v1"]["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "canary_in_progress"
    client.post(f"/v1/endpoints/{eid}/promote", params=q(project), headers=DEV)
    assert client.post(f"/v1/endpoints/{eid}/promote", params=q(project), headers=DEV).json()["error"]["code"] == "no_canary"
    assert client.post(f"/v1/endpoints/{eid}/rollback", params=q(project), headers=DEV).json()["error"]["code"] == "no_canary"
    assert deploy(client, project, eid, bot["v2"]["id"], strategy="canary", traffic_percent=5).json()["error"]["code"] == "already_serving"
    assert deploy(client, project, eid, bot["v1"]["id"], strategy="canary", traffic_percent=100).status_code == 422
    assert deploy(client, project, eid, bot["v1"]["id"], strategy="canary").status_code == 422
    assert deploy(client, project, eid, bot["v1"]["id"], traffic_percent=50).status_code == 422
    empty = client.post("/v1/endpoints", params=q(project), json={"name": "empty", "type": "dedicated", "gpu_type": "H200"},
                        headers=DEV).json()
    r = deploy(client, project, empty["id"], bot["v1"]["id"], strategy="canary", traffic_percent=10)
    assert r.json()["error"]["code"] == "no_stable_route"


def test_catalogue_stable_with_a_fine_tuned_canary(client, project, bot, endpoint, clock):
    base = catalogue(client, project)["id"]
    ship(client, project, bot["v1"]["id"], clock)
    deploy(client, project, endpoint["id"], base)
    r = deploy(client, project, endpoint["id"], bot["v1"]["id"], strategy="canary", traffic_percent=25).json()
    assert sorted(x["traffic_percent"] for x in r["routes"]) == [25, 75]
    client.post(f"/v1/endpoints/{endpoint['id']}/promote", params=q(project), headers=DEV)
    assert catalogue(client, project)["stage"] == "approved"            # shared versions never change stage
    assert version(client, project, bot["v1"]["id"])["stage"] == "live"
    assert approve(client, project, base).json()["error"]["code"] == "catalogue_version"


def test_stage_follows_every_endpoint(client, project, bot, endpoint, clock):
    for v in ("v1", "v2"):
        ship(client, project, bot[v]["id"], clock)
    other = client.post("/v1/endpoints", params=q(project), json={"name": "other", "type": "dedicated", "gpu_type": "H200"},
                        headers=DEV).json()
    deploy(client, project, endpoint["id"], bot["v1"]["id"])
    deploy(client, project, other["id"], bot["v2"]["id"])
    deploy(client, project, other["id"], bot["v1"]["id"], strategy="canary", traffic_percent=20)
    assert version(client, project, bot["v1"]["id"])["stage"] == "live"   # stable on one endpoint, canary on another
    client.post(f"/v1/endpoints/{other['id']}/rollback", params=q(project), headers=DEV)
    assert version(client, project, bot["v1"]["id"])["stage"] == "live"
    client.delete(f"/v1/endpoints/{endpoint['id']}", params=q(project), headers=DEV)
    assert version(client, project, bot["v1"]["id"])["stage"] == "approved"


def test_deleting_an_endpoint_mid_canary(client, project, bot, canary):
    assert client.delete(f"/v1/endpoints/{canary['id']}", params=q(project), headers=DEV).status_code == 204
    assert version(client, project, bot["v1"]["id"])["stage"] == "approved"
    assert version(client, project, bot["v2"]["id"])["stage"] == "approved"


# Reject and archive

def test_reject_and_archive(client, project, bot, endpoint, clock):
    ship(client, project, bot["v1"]["id"], clock)
    deploy(client, project, endpoint["id"], bot["v1"]["id"])
    r = client.post(f"/v1/model-versions/{bot['v1']['id']}/archive", params=q(project), headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_in_use"
    assert client.post(f"/v1/model-versions/{bot['v1']['id']}/reject", params=q(project), headers=ADMIN).json()["error"]["code"] == "invalid_stage"
    client.delete(f"/v1/endpoints/{endpoint['id']}", params=q(project), headers=DEV)
    assert client.post(f"/v1/model-versions/{bot['v1']['id']}/archive", params=q(project), headers=DEV).json()["stage"] == "archived"
    assert client.post(f"/v1/model-versions/{bot['v2']['id']}/reject", params=q(project), headers=ADMIN).json()["stage"] == "rejected"
    r = client.post("/v1/evaluations", params=q(project), json={"model_version_id": bot["v2"]["id"],
                                                                 "baseline_version_id": catalogue(client, project)["id"]}, headers=DEV)
    assert r.json()["error"]["code"] == "invalid_stage"


# Settings, roles and the whole flow

def test_only_admins_change_settings(client, project):
    r = client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=DEV)
    assert r.status_code == 403
    assert client.patch(f"/v1/projects/{project['id']}", json={"name": "x"}, headers=ADMIN).status_code == 422
    r = client.patch(f"/v1/projects/{project['id']}", json={"default_eval_suite": "reasoning", "max_regression": 0.01}, headers=ADMIN)
    assert r.json()["settings"] == {"require_eval_gate": True, "auto_approve": False, "default_eval_suite": "reasoning",
                                    "max_regression": 0.01}
    assert client.get(f"/v1/projects/{project['id']}", headers=DEV).json()["settings"]["default_eval_suite"] == "reasoning"
    r = client.patch(f"/v1/projects/{project['id']}", json={"default_eval_suite": "none"}, headers=ADMIN)
    assert r.json()["settings"]["default_eval_suite"] is None


def test_inference_users_cannot_change_the_lifecycle(client, project, bot, canary):
    for path in (f"/v1/model-versions/{bot['v1']['id']}/approve", f"/v1/endpoints/{canary['id']}/promote",
                 f"/v1/endpoints/{canary['id']}/rollback"):
        assert client.post(path, params=q(project), headers=APP).status_code in (403, 404), path
    r = client.post("/v1/evaluations", params=q(project), json={"model_version_id": bot["v1"]["id"]}, headers=APP)
    assert r.status_code in (403, 404)


def test_dataset_to_live_endpoint(client, project, endpoint, clock):
    """SPEC.md 1: dataset, fine-tune, evaluate, register, deploy as a canary, promote. No manual step but approve."""
    client.patch(f"/v1/projects/{project['id']}", json={"default_eval_suite": "general"}, headers=ADMIN)
    d = client.post("/v1/datasets", params=q(project), json={"name": "chats"}, headers=DEV).json()
    st.get_storage().put(d["uri"], json.dumps({"prompt": "a", "completion": "b"}).encode())
    client.post(f"/v1/datasets/{d['id']}/complete", params=q(project), headers=DEV)
    base = catalogue(client, project)["id"]
    deploy(client, project, endpoint["id"], base)
    job = client.post("/v1/training-jobs", params=q(project), json={"base_model_version_id": base, "dataset_id": d["id"],
                                                                     "output_model_name": "helpdesk", "gpu_type": "H200"},
                      headers=DEV).json()
    clock.t += 10
    reconciler.run_once()                                    # job succeeds, version registered, default evaluation starts
    vid = client.get(f"/v1/training-jobs/{job['id']}", params=q(project), headers=DEV).json()["model_version_id"]
    evals = client.get("/v1/evaluations", params={**q(project), "model_version_id": vid}, headers=DEV).json()["items"]
    assert len(evals) == 1 and evals[0]["baseline_version_id"] == base and evals[0]["created_by"] == "reconciler"
    clock.t += 10
    reconciler.run_once()                                    # evaluation finishes
    assert version(client, project, vid)["lineage"]["evaluation_id"] == evals[0]["id"]
    assert approve(client, project, vid).status_code == 200
    deploy(client, project, endpoint["id"], vid, strategy="canary", traffic_percent=10)
    final = client.post(f"/v1/endpoints/{endpoint['id']}/promote", params=q(project), headers=DEV).json()
    assert [(r["model_name"], r["traffic_percent"]) for r in final["routes"]] == [("helpdesk", 100)]
    chat = client.post("/v1/playground/chat", params=q(project),
                       json={"endpoint_id": endpoint["id"], "messages": [{"role": "user", "content": "hi"}]}, headers=DEV)
    assert chat.status_code == 200
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        actions = [a.action for a in db.query(models.AuditLog).order_by(models.AuditLog.at)]
    for expected in ("evaluation.create", "model_version.stage", "endpoint.deploy", "endpoint.promote"):
        assert expected in actions


def test_tenant_isolation(client, project, bot, canary, clock):                             # test 1 for evaluations
    e = client.get("/v1/evaluations", params=q(project), headers=DEV).json()["items"][0]
    assert client.get("/v1/evaluations", params=q(project), headers=OTHER).status_code == 404
    assert client.get(f"/v1/evaluations/{e['id']}", params=q(project), headers=OTHER).status_code == 404
    assert client.patch(f"/v1/projects/{project['id']}", json={"auto_approve": True}, headers=OTHER).status_code == 404

    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 8, "admin_email": "admin@rival.test"},
                      headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": ["models", "inference", "k8s"]}, headers=OPERATOR)
    rival = {"Authorization": "Bearer dev:admin@rival.test"}
    rp = client.post("/v1/projects", json={"name": "rival-lab", "gpu_quota": 4, "services": ["models", "inference"],
                                           "new_cluster": {"name": "r1", "type": "kubernetes", "gpu_type": "H100", "gpu_count": 4}},
                     headers=rival).json()
    rq = {"project_id": rp["id"]}
    assert client.get("/v1/evaluations", params=rq, headers=rival).json()["items"] == []
    assert client.get(f"/v1/evaluations/{e['id']}", params=rq, headers=rival).status_code == 404
    for path in (f"/v1/model-versions/{bot['v1']['id']}/approve", f"/v1/model-versions/{bot['v1']['id']}/reject",
                 f"/v1/model-versions/{bot['v1']['id']}/archive", f"/v1/endpoints/{canary['id']}/promote",
                 f"/v1/endpoints/{canary['id']}/rollback"):
        assert client.post(path, params=rq, headers=rival).status_code == 404, path
    r = client.post("/v1/evaluations", params=rq, json={"model_version_id": bot["v2"]["id"]}, headers=rival)
    assert r.status_code == 404
    r = client.post("/v1/evaluations", params=rq, json={"model_version_id": bot["v2"]["id"], "baseline_version_id": bot["v1"]["id"]},
                    headers=rival)
    assert r.status_code == 404


def test_stage_changes_reach_the_registry(client, project, bot, canary):
    """Every stage change is mirrored to the registry after commit (RegistryAdapter.set_stage)."""
    from app.adapters import registry
    name = f"{project['id']}.bot"
    client.post(f"/v1/endpoints/{canary['id']}/promote", params=q(project), headers=DEV)
    calls = [c for c in registry.get_registry().calls if c[0] == "set_stage" and c[1] == name]
    final = {}
    for _, _, number, stage in calls:
        final[number] = stage
    assert final == {1: "approved", 2: "live"}
    assert ("set_stage", name, 2, "canary") in calls
