"""A2.5 Experiment tracking and registry, A2.6 Managed fine-tuning, A2.7 Evaluation, and E14 (tune to serve: the tuned
model is registered, evaluated and promoted to an endpoint), all through the HTTP API with the mock adapters. The real
MLflow tracking client is tested against a stub MLflow server.
"""
import json

import httpx
import pytest

from app.adapters import evaluation as ev_adapter, serving as sv, storage as st, training as tr
from app.products.workloads.adapters import tracking as trk

from .conftest import ADMIN, DEV
from .workloads_support import RIVAL, VIEWER, Clock, lab, q, rival  # noqa: F401

DATA = "\n".join(json.dumps(r) for r in [
    {"messages": [{"role": "user", "content": "Reset my password"}, {"role": "assistant", "content": "Use the portal"}]},
    {"prompt": "Opening hours?", "completion": "9 to 5"},
]).encode()


@pytest.fixture()
def clock(client):
    c = Clock()
    tr._instance = tr.MockTraining(queued_seconds=1, running_seconds=5, clock=c)
    ev_adapter._instance = ev_adapter.MockEval(queued_seconds=1, running_seconds=3, clock=c)
    return c


def dataset(client, project, headers=DEV, name="helpdesk"):
    d = client.post("/v1/datasets", params=q(project), json={"name": name}, headers=headers).json()
    st.get_storage().put(d["uri"], DATA)
    r = client.post(f"/v1/datasets/{d['id']}/complete", params=q(project), headers=headers)
    assert r.json()["status"] == "ready", r.text
    return r.json()["id"]


def base_version(client, project, headers=DEV):
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=headers).json()["items"]
    return next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]["id"]


def fine_tune(client, project, method="lora", headers=DEV, name="helpdesk-bot"):
    if headers is VIEWER:          # a viewer cannot upload; borrow a developer's dataset to reach the fine-tune check
        ds = dataset(client, project, DEV, name=f"ds-{name}")
    else:
        ds = dataset(client, project, headers, name=f"ds-{name}")
    body = {"base_model_version_id": base_version(client, project, headers), "dataset_id": ds, "output_model_name": name,
            "method": method, "gpu_type": "H200", "gpu_count": 2}
    return client.post("/v1/workloads/fine-tunes", params=q(project), json=body, headers=headers)


def get(client, project, ft_id, headers=DEV):
    r = client.get(f"/v1/workloads/fine-tunes/{ft_id}", params=q(project), headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("method", ["lora", "full"])
def test_e14_tune_to_serve(client, lab, clock, method):
    """E14: tune to serve - the tuned model is registered, evaluated and promoted to an endpoint."""
    r = fine_tune(client, lab, method)
    assert r.status_code == 201, r.text
    ft = r.json()
    assert ft["status"] == "training" and ft["method"] == method and ft["model_version"] is None
    early = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/promote", params=q(lab), headers=DEV,
                        json={"new_endpoint": {"name": "helpdesk", "gpu_type": "H200"}})
    assert early.status_code == 409 and early.json()["error"]["code"] == "not_promotable"

    clock.t += 10                                                    # training finishes: version registered, eval starts
    ft = get(client, lab, ft["id"])
    assert ft["status"] == "evaluating" and ft["training_job"]["status"] == "succeeded"
    v = ft["model_version"]
    assert v["stage"] == "candidate" and v["kind"] == method and v["registry"]["version"] == 1
    assert v["base"]["model_name"] == "llama-3.1-8b-instruct" and v["base"]["source"] == "catalogue"   # linked to the catalogue

    clock.t += 10                                                    # evaluation finishes: report attached, gate passed
    ft = get(client, lab, ft["id"])
    report = ft["model_version"]["evaluation"]
    assert ft["status"] == "ready_to_promote" and report["status"] == "succeeded" and report["gate_passed"] is True
    assert set(report["results"]["tasks"]) == {"mmlu", "arc_challenge", "hellaswag"}

    r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/promote", params=q(lab), headers=DEV,
                    json={"new_endpoint": {"name": "helpdesk", "gpu_type": "H200"}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "promoted" and out["endpoint"]["status"] == "ready" and out["endpoint"]["url"]
    ep = client.get(f"/v1/endpoints/{out['endpoint']['id']}", params=q(lab), headers=DEV).json()
    assert [(x["model_version_id"], x["traffic_percent"], x["kind"]) for x in ep["routes"]] == [(v["id"], 100, method)]
    versions = client.get("/v1/workloads/registry/versions", params=q(lab), headers=DEV).json()["items"]
    assert [(x["id"], x["stage"]) for x in versions] == [(v["id"], "live")]
    assert any(c[0] == "set_routes" for c in sv.get_serving().calls)
    assert client.post(f"/v1/workloads/fine-tunes/{ft['id']}/promote", params=q(lab), headers=DEV,
                       json={"endpoint_id": ep["id"]}).status_code == 409             # already promoted


def test_promote_to_existing_endpoint_and_failed_gate(client, lab, clock):
    ep = client.post("/v1/endpoints", params=q(lab), json={"name": "prod", "gpu_type": "H200"}, headers=DEV).json()
    good = fine_tune(client, lab).json()
    ev_adapter.get_eval().lead = -0.2                                # the next evaluation scores below the baseline
    clock.t += 10
    get(client, lab, good["id"])
    ev_adapter.get_eval().lead = 0.02
    clock.t += 10
    ft = get(client, lab, good["id"])
    assert ft["status"] == "rejected" and ft["model_version"]["stage"] == "rejected"
    assert ft["model_version"]["evaluation"]["gate_passed"] is False
    r = client.post(f"/v1/workloads/fine-tunes/{good['id']}/promote", params=q(lab), json={"endpoint_id": ep["id"]}, headers=DEV)
    assert r.status_code == 409
    second = fine_tune(client, lab, name="helpdesk-bot-2").json()
    clock.t += 10
    get(client, lab, second["id"])
    clock.t += 10
    r = client.post(f"/v1/workloads/fine-tunes/{second['id']}/promote", params=q(lab), json={"endpoint_id": ep["id"]}, headers=DEV)
    assert r.status_code == 200 and r.json()["endpoint"]["id"] == ep["id"]
    both = client.post(f"/v1/workloads/fine-tunes/{second['id']}/promote", params=q(lab), headers=DEV,
                       json={"endpoint_id": ep["id"], "new_endpoint": {"name": "x2", "gpu_type": "H200"}})
    assert both.status_code == 422


def test_promote_needs_inference_rights(client, lab, clock):
    ft = fine_tune(client, lab).json()
    clock.t += 20
    get(client, lab, ft["id"])
    clock.t += 20
    client.put(f"/v1/projects/{lab['id']}/services", headers=ADMIN,
               json={"services": ["k8s", "slurm", "jobs", "workspaces", "models", "retrieval"]})
    r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/promote", params=q(lab), headers=DEV,
                    json={"new_endpoint": {"name": "helpdesk", "gpu_type": "H200"}})
    assert r.status_code == 403 and r.json()["error"]["code"] == "service_not_enabled"
    assert fine_tune(client, lab, headers=VIEWER, name="viewer-try").status_code == 403


def test_fine_tune_isolation(client, lab, rival, clock):
    mine = fine_tune(client, lab).json()
    assert client.get(f"/v1/workloads/fine-tunes/{mine['id']}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get("/v1/workloads/fine-tunes", params=q(lab), headers=RIVAL).status_code == 404
    assert client.get("/v1/workloads/fine-tunes", params=q(rival), headers=RIVAL).json()["items"] == []
    clock.t += 10
    get(client, lab, mine["id"])
    assert client.get("/v1/workloads/registry/versions", params=q(rival), headers=RIVAL).json()["items"] == []
    r = client.post(f"/v1/workloads/fine-tunes/{mine['id']}/promote", params=q(rival), headers=RIVAL,
                    json={"new_endpoint": {"name": "steal", "gpu_type": "H100"}})
    assert r.status_code == 404


# A2.5 experiments

def test_experiments_and_runs_per_tenant(client, lab, rival):
    exps = client.get("/v1/workloads/experiments", params=q(lab), headers=DEV).json()["items"]
    assert [e["name"] for e in exps] == ["default"] and exps[0]["mlflow_name"].endswith(f"{lab['id']}/default")
    r = client.post("/v1/workloads/experiments", params=q(lab), json={"name": "sweeps"}, headers=DEV)
    assert r.status_code == 201
    assert client.post("/v1/workloads/experiments", params=q(lab), json={"name": "sweeps"}, headers=DEV).status_code == 409
    run = client.post(f"/v1/workloads/experiments/{r.json()['id']}/runs", params=q(lab), headers=DEV,
                      json={"run_name": "lr-2e-4", "params": {"lr": 0.0002}, "metrics": {"loss": 0.41}}).json()
    runs = client.get(f"/v1/workloads/experiments/{r.json()['id']}/runs", params=q(lab), headers=DEV).json()["items"]
    assert [(x["run_id"], x["metrics"]) for x in runs] == [(run["run_id"], {"loss": 0.41})]
    theirs = client.get("/v1/workloads/experiments", params=q(rival), headers=RIVAL).json()["items"]
    t_runs = client.get(f"/v1/workloads/experiments/{theirs[0]['id']}/runs", params=q(rival), headers=RIVAL).json()["items"]
    assert t_runs == []                                                      # runs listed per tenant only
    assert client.get(f"/v1/workloads/experiments/{r.json()['id']}/runs", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(f"/v1/workloads/experiments/{theirs[0]['id']}/runs", params=q(lab), headers=DEV).status_code == 404
    assert client.post("/v1/workloads/experiments", params=q(lab), json={"name": "v1x"}, headers=VIEWER).status_code == 403


def test_mlflow_tracking_client_against_stub():
    seen = []
    exps = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path.removeprefix("/api/2.0/mlflow/")
        body = json.loads(request.content) if request.content else {}
        if path == "experiments/create":
            if body["name"] in exps:
                return httpx.Response(400, json={"error_code": "RESOURCE_ALREADY_EXISTS", "message": "exists"})
            exps[body["name"]] = str(len(exps) + 7)
            return httpx.Response(200, json={"experiment_id": exps[body["name"]]})
        if path == "experiments/get-by-name":
            return httpx.Response(200, json={"experiment": {"experiment_id": exps[request.url.params["experiment_name"]]}})
        if path == "runs/create":
            return httpx.Response(200, json={"run": {"info": {"run_id": "r1", "experiment_id": body["experiment_id"]}}})
        if path in ("runs/log-batch", "runs/update"):
            return httpx.Response(200, json={})
        if path == "runs/search":
            assert body["experiment_ids"] == ["7"]
            return httpx.Response(200, json={"runs": [{"info": {"run_id": "r1", "experiment_id": "7", "run_name": "a",
                                                                 "status": "FINISHED", "start_time": "1700000000000"},
                                                        "data": {"metrics": [{"key": "loss", "value": 0.4}],
                                                                 "params": [{"key": "lr", "value": "0.1"}],
                                                                 "tags": [{"key": "mlflow.user", "value": "x"},
                                                                          {"key": "team", "value": "a"}]}}]})
        return httpx.Response(404, json={"error_code": "ENDPOINT_NOT_FOUND"})

    c = trk.MlflowTracking("http://mlflow.test", client=httpx.Client(base_url="http://mlflow.test",
                                                                     transport=httpx.MockTransport(handler)))
    assert c.create_experiment("org/p/default", {"project_id": "p"}) == "7"
    assert c.create_experiment("org/p/default", {"project_id": "p"}) == "7"           # already exists: looked up by name
    assert c.log_run("7", "a", {"lr": 0.1}, {"loss": 0.4}, {}) == "r1"
    batch = json.loads(next(r for r in seen if r.url.path.endswith("log-batch")).content)
    assert batch["params"] == [{"key": "lr", "value": "0.1"}] and batch["metrics"][0]["key"] == "loss"
    runs = c.search_runs(["7"])
    assert runs[0]["metrics"] == {"loss": 0.4} and runs[0]["tags"] == {"team": "a"}
