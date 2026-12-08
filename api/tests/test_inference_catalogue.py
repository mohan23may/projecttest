"""Model catalogue licence and provenance gate (A1.6) and the model onboarding pipeline (A1.22)."""
from app import config

from .conftest import ADMIN, DEV, OTHER
from .inference_helpers import BASE, chat, clock, dedicated, new_key, q, rival, signup  # noqa: F401


def own_model(client, project, name="support-bot", base="meta-llama/Llama-3.1-8B-Instruct", uri="s3://harbour/bot/v1"):
    body = {"name": name, **({"base_model": base} if base else {})}
    m = client.post("/v1/models", params=q(project), json=body, headers=DEV).json()
    v = client.post(f"/v1/models/{m['id']}/versions", params=q(project), json={"artifact_uri": uri}, headers=DEV).json()
    return m, v


def deploy(client, project, endpoint_id, version_id, **body):
    return client.post(f"/v1/endpoints/{endpoint_id}/deploy", params=q(project), json={"model_version_id": version_id, **body},
                       headers=DEV)


def test_catalogue_lists_licence_and_provenance(client, project):
    r = client.get(f"{BASE}/catalogue", params=q(project), headers=DEV).json()
    llama = next(i for i in r["items"] if i["name"] == "llama-3.1-8b-instruct")
    assert llama["licence_id"] == "Llama 3.1 Community License" and llama["licence_approved"]
    assert llama["source_repo"] == "meta-llama/Llama-3.1-8B-Instruct" and llama["model_card"]["parameters"] == "8B"
    assert llama["revision"] is None and llama["mirrored"] is False         # pinned when mirrored; no invented hash
    assert "bge-m3" in r["approved"]
    assert client.get(f"{BASE}/catalogue", params=q(project), headers=OTHER).status_code == 404


def test_unapproved_licence_cannot_be_deployed(client, project):
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    _, v = own_model(client, project, "mystery", base="someone/unknown-model")
    r = deploy(client, project, ep["id"], v["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "licence_not_approved"
    m, v = own_model(client, project, "nc-model", base=None)
    client.put(f"{BASE}/models/{m['id']}/provenance", params=q(project), json={"licence_id": "CC-BY-NC-4.0"}, headers=DEV)
    assert deploy(client, project, ep["id"], v["id"]).json()["error"]["code"] == "licence_not_approved"
    p = client.put(f"{BASE}/models/{m['id']}/provenance", params=q(project), headers=DEV, json={
        "licence_id": "Apache-2.0", "source_repo": "harbour/nc-model", "revision": "v1", "sha256": "a" * 64,
        "model_card": {"intended_use": "triage notes"}}).json()
    assert p["approved"] and p["basis"] == "provenance_record"
    assert deploy(client, project, ep["id"], v["id"]).status_code == 200
    statuses = {x["name"]: x for x in client.get(f"{BASE}/catalogue", params=q(project), headers=DEV).json()["project_models"]}
    assert statuses["mystery"]["basis"] == "unknown_base_model" and not statuses["mystery"]["approved"]


def test_licence_withdrawn_stops_serving(client, project, clock):
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    m, v = own_model(client, project)
    deploy(client, project, ep["id"], v["id"])
    key = new_key(client, project)
    model_name = f"{project['name']}/chat"
    assert chat(client, key, model=model_name).status_code == 200
    client.put(f"{BASE}/models/{m['id']}/provenance", params=q(project), json={"licence_id": "Proprietary-Unknown"}, headers=DEV)
    r = chat(client, key, model=model_name)
    assert r.status_code == 403 and r.json()["error"]["code"] == "licence_not_approved"
    client.put(f"{BASE}/models/{m['id']}/provenance", params=q(project), json={"licence_id": "MIT"}, headers=DEV)
    assert chat(client, key, model=model_name).status_code == 200


def test_catalogue_model_outside_approved_list_is_neither_deployed_nor_served(client, project, clock, monkeypatch):
    monkeypatch.setattr(config, "INFERENCE_APPROVED_LICENCES", ["Apache-2.0", "MIT"])
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=DEV).json()["items"]
    llama = next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]["id"]
    assert deploy(client, project, ep["id"], llama).json()["error"]["code"] == "licence_not_approved"
    signup(client, project)
    key = new_key(client, project)
    assert chat(client, key).status_code == 404                      # not in the serverless pool
    assert chat(client, key, model="qwen2.5-7b-instruct").status_code == 200
    assert "llama-3.1-8b-instruct" not in [i["model"] for i in client.get(f"{BASE}/serverless/models").json()["items"]]


def test_provenance_tenant_isolation(client, project):
    m, _ = own_model(client, project)
    r = rival(client)
    assert client.put(f"{BASE}/models/{m['id']}/provenance", params=q(r["project"]), json={"licence_id": "MIT"},
                      headers=r["headers"]).status_code == 404
    assert client.put(f"{BASE}/models/{m['id']}/provenance", params=q(project), json={"licence_id": "MIT"},
                      headers=OTHER).status_code == 404
    names = [x["name"] for x in client.get(f"{BASE}/catalogue", params=q(r["project"]), headers=r["headers"]).json()["project_models"]]
    assert names == []


def onboarding_setup(client, project):
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV).json()
    m, v = own_model(client, project)
    assert deploy(client, project, ep["id"], v["id"]).status_code == 200      # the stable version the canary sits beside
    return ep, m, v


def onboard(client, project, ep, v, **body):
    r = client.post(f"{BASE}/onboarding", params=q(project), json={"model_version_id": v["id"], "endpoint_id": ep["id"], **body},
                    headers=DEV)
    assert r.status_code == 201, r.text
    return r.json()


def test_a1_22_pipeline_runs_every_step_to_a_canary(client, project):
    ep, m, v = onboarding_setup(client, project)
    run = onboard(client, project, ep, v, quantisation="fp8", min_tokens_per_second=1000)
    assert run["status"] == "succeeded"
    assert [(s["step"], s["status"]) for s in run["steps"]] == [
        ("licence_gate", "passed"), ("quantise", "passed"), ("benchmark", "passed"), ("quality_gate", "passed"),
        ("parser_tests", "passed"), ("canary_release", "passed")]
    steps = {s["step"]: s["detail"] for s in run["steps"]}
    assert steps["quantise"]["artifact_uri"] == "s3://harbour/bot/v1-fp8"
    assert steps["quality_gate"]["delta"] == 0.004 and steps["parser_tests"]["parser"] == "llama3_json"
    endpoint = client.get(f"/v1/endpoints/{ep['id']}", params=q(project), headers=DEV).json()
    assert endpoint["canary"]["canary_version_id"] == run["candidate_version_id"]
    assert sorted(r["traffic_percent"] for r in endpoint["routes"]) == [10, 90]
    assert client.get(f"{BASE}/onboarding/{run['id']}", params=q(project), headers=DEV).json()["status"] == "succeeded"


def test_pipeline_stops_at_the_first_failure(client, project):
    ep, m, v = onboarding_setup(client, project)
    run = onboard(client, project, ep, v, quantisation="int4", quality_tolerance=0.01)
    assert run["status"] == "failed"
    assert [(s["step"], s["status"]) for s in run["steps"]][3:] == [
        ("quality_gate", "failed"), ("parser_tests", "not_run"), ("canary_release", "not_run")]
    assert run["steps"][3]["error"]["code"] == "quality_gate_failed"
    assert client.get(f"/v1/endpoints/{ep['id']}", params=q(project), headers=DEV).json()["canary"] is None
    versions = client.get(f"/v1/models/{m['id']}/versions", params=q(project), headers=DEV).json()["items"]
    assert {x["stage"] for x in versions if x["id"] == run["candidate_version_id"]} == {"candidate"}   # never approved

    run = onboard(client, project, ep, v, licence={"licence_id": "CC-BY-NC-4.0", "source_repo": "harbour/bot"})
    assert [s["status"] for s in run["steps"]] == ["failed"] + ["not_run"] * 5
    assert run["steps"][0]["error"]["code"] == "licence_not_approved" and run["candidate_version_id"] is None

    run = onboard(client, project, ep, v, licence={"licence_id": "Apache-2.0"}, min_tokens_per_second=10_000)
    assert run["steps"][2]["status"] == "failed" and run["steps"][2]["error"]["code"] == "below_throughput_target"


def test_onboarding_tenant_isolation(client, project):
    ep, m, v = onboarding_setup(client, project)
    run = onboard(client, project, ep, v)
    r = rival(client)
    assert client.get(f"{BASE}/onboarding", params=q(r["project"]), headers=r["headers"]).json()["items"] == []
    assert client.get(f"{BASE}/onboarding/{run['id']}", params=q(r["project"]), headers=r["headers"]).status_code == 404
    assert client.get(f"{BASE}/onboarding", params=q(project), headers=OTHER).status_code == 404
    rival_ep = client.post("/v1/endpoints", params=q(r["project"]), json={"name": "rv", "type": "serverless"}, headers=r["headers"]).json()
    x = client.post(f"{BASE}/onboarding", params=q(r["project"]), json={"model_version_id": v["id"], "endpoint_id": rival_ep["id"]},
                    headers=r["headers"])
    assert x.status_code == 404
