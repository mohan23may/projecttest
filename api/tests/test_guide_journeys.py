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


def test_a_new_project_on_a_shared_cluster_starts_its_gpus_journey(client):
    """A namespace on the organisation's shared cluster is not the project's own compute: a new project's GPUs journey
    starts at the first step; a cluster made in the project completes it, and only for that project."""
    shared = next(c for c in client.get("/v1/clusters", headers=ADMIN).json() if c["name"] == "shared-serve")
    others = client.post("/v1/projects", json={"name": "first-on-shared", "environment": "development", "services": ["k8s"],
                                               "gpu_quota": 0, "cluster_id": shared["id"]}, headers=ADMIN)
    assert others.status_code == 201, others.text
    p = client.post("/v1/projects", json={"name": "fresh", "environment": "development", "services": ["k8s"],
                                          "gpu_quota": 8, "cluster_id": shared["id"]}, headers=ADMIN).json()["id"]
    g, body = _journey(client, p, "gpus")
    assert g["done"] == 0 and g["steps"][0]["state"] == "current"
    org = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    client.put(f"/v1/internal/platform/organisations/{org}/quotas", json={"quotas": {"H200": 32}},
               headers={"X-Operator-Key": "dev-operator-key"})
    assert client.post("/v1/platform/clusters", params={"project_id": p}, json={"name": "fresh-k8s", "shape": "k8s-h200-small"},
                       headers=ADMIN).status_code == 201
    g, _ = _journey(client, p, "gpus")
    assert {s["key"]: s["state"] for s in g["steps"]}["shape"] == "done"
    o, _ = _journey(client, others.json()["id"], "gpus")
    assert o["done"] == 0                                                 # the other project on the shared cluster is untouched
    assert client.get(f"/v1/projects/{p}/journeys", headers=OTHER).status_code == 404
