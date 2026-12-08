"""Guided journeys (docs/REDESIGN.md section 2): steps derived from project state, nothing stored."""
from .conftest import ADMIN, OTHER


def _journey(client, p, key):
    r = client.get(f"/v1/projects/{p}/journeys", headers=ADMIN)
    assert r.status_code == 200, r.text
    return next(j for j in r.json()["journeys"] if j["key"] == key), r.json()


def test_journeys_follow_project_state(client):
    p = client.post("/v1/projects", json={"name": "journeys", "environment": "development",
                                          "services": ["inference", "serverless", "models"], "gpu_quota": 0}, headers=ADMIN).json()["id"]
    j, body = _journey(client, p, "trained-model")
    assert [s["key"] for s in j["steps"]] == ["bring", "tier", "protect", "key", "test", "live"]
    assert j["steps"][0]["state"] == "current" and j["done"] == 0
    assert body["next"]["state"] == "current"
    assert {x["key"] for x in body["journeys"]} == {"trained-model", "ready-made", "fine-tune", "gpus", "scale"}
    client.post(f"/v1/api-keys?project_id={p}", json={"name": "app"}, headers=ADMIN)
    client.put(f"/v1/gateway/guardrails?project_id={p}", json={"input": {"jailbreak": True}}, headers=ADMIN)
    j, _ = _journey(client, p, "trained-model")
    states = {s["key"]: s["state"] for s in j["steps"]}
    assert states["key"] == "done" and states["protect"] == "done" and states["bring"] == "current"
    f, _ = _journey(client, p, "fine-tune")
    assert {s["key"]: s["state"] for s in f["steps"]}["base"] == "blocked"     # needs a dataset first


def test_journeys_tenant_isolation(client):
    p = client.get("/v1/projects", headers=ADMIN).json()
    pid = (p[0] if isinstance(p, list) else p["items"][0])["id"] if p else None
    if pid is None:
        pid = client.post("/v1/projects", json={"name": "iso", "environment": "development", "services": [], "gpu_quota": 0},
                          headers=ADMIN).json()["id"]
    assert client.get(f"/v1/projects/{pid}/journeys", headers=OTHER).status_code == 404
