"""A2.3 Workspaces: JupyterHub notebook servers (mock by default), framework images, idle culling, GPU quota and
tenant isolation. The real JupyterHub REST client is tested against a stub hub ("done when": a user opens a workspace).
"""
import json
from datetime import datetime, timezone

import httpx
import pytest

from app.products.workloads.adapters import jupyterhub as jh

from .conftest import ADMIN, DEV
from .workloads_support import OPERATOR, RIVAL, VIEWER, Clock, lab, q, rival  # noqa: F401

BASE = "/v1/workloads/workspaces"


@pytest.fixture()
def hub(client):
    c = Clock()
    jh._instance = jh.MockJupyterHub(start_seconds=30, clock=c)
    return jh._instance


def create(client, project, name="nb", headers=DEV, **extra):
    return client.post(BASE, params=q(project), json={"name": name, **extra}, headers=headers)


def test_user_opens_a_workspace(client, lab, hub):
    images = client.get(f"{BASE}/images", params=q(lab), headers=DEV).json()
    assert {i["key"] for i in images["images"]} >= {"pytorch", "tensorflow"} and {"key": "gpu-1", "gpus": 1} in images["profiles"]
    r = create(client, lab, profile="gpu-1", image="pytorch")
    assert r.status_code == 201, r.text
    w = r.json()
    assert w["status"] == "starting" and w["gpus"] == 1 and w["owner"] == "dev@harbourbank.test"
    user, server, profile, image = hub.calls[0][1:]
    assert server == "nb" and profile == "gpu-1" and image.startswith("quay.io/jupyter/pytorch-notebook")
    hub.clock.t += 31
    w = client.get(f"{BASE}/{w['id']}", params=q(lab), headers=DEV).json()
    assert w["status"] == "running" and w["url"] == f"/user/{user}/nb/"
    assert create(client, lab).status_code == 409
    r = client.post(f"{BASE}/{w['id']}/stop", params=q(lab), headers=DEV)
    assert r.json()["status"] == "stopped" and hub.calls[-1] == ("stop", user, "nb")
    r = client.post(f"{BASE}/{w['id']}/start", params=q(lab), headers=DEV)
    assert r.status_code == 200 and r.json()["status"] == "starting"


def test_gpu_workspaces_count_against_quota(client, lab, hub):
    for i in range(4):
        assert create(client, lab, name=f"g{i}", profile="gpu-4").status_code == 201      # 16 GPUs = project quota
    r = create(client, lab, name="g5", profile="gpu-1")
    assert r.status_code == 403 and r.json()["error"]["code"] == "quota_exceeded"
    assert create(client, lab, name="cpu-only", profile="cpu").status_code == 201


def test_only_owner_or_admin_stops(client, lab, hub):
    w = create(client, lab).json()
    from .conftest import as_user
    other_dev = as_user("dev2@harbourbank.test")
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:                     # a second developer in ML engineering
        g = db.query(models.Group).filter_by(name="ML engineering").one()
        u = models.User(organisation_id=g.organisation_id, email="dev2@harbourbank.test")
        db.add(u)
        db.flush()
        db.add(models.GroupMember(group_id=g.id, user_id=u.id))
        db.commit()
    assert client.post(f"{BASE}/{w['id']}/stop", params=q(lab), headers=other_dev).status_code == 403
    assert client.post(f"{BASE}/{w['id']}/stop", params=q(lab), headers=ADMIN).status_code == 200
    assert create(client, lab, name="v1", headers=VIEWER).status_code == 403


def test_idle_culling(client, lab, hub):
    assert client.put(f"{BASE}/settings", params=q(lab), json={"idle_cull_minutes": 30}, headers=DEV).status_code == 403
    assert client.put(f"{BASE}/settings", params=q(lab), json={"idle_cull_minutes": 30}, headers=ADMIN).json() == {"idle_cull_minutes": 30}
    idle = create(client, lab, name="idle").json()
    busy = create(client, lab, name="busy").json()
    hub.clock.t += 31 * 60
    hub.touch(hub.calls[1][1], "busy")
    assert client.post("/v1/internal/workloads/workspaces/cull", headers=DEV).status_code == 403    # operator only
    r = client.post("/v1/internal/workloads/workspaces/cull", headers=OPERATOR)
    assert r.json() == {"stopped": [idle["id"]]}
    assert client.get(f"{BASE}/{busy['id']}", params=q(lab), headers=DEV).json()["status"] == "running"
    assert client.get(f"{BASE}/{idle['id']}", params=q(lab), headers=DEV).json()["status"] == "stopped"


def test_tenant_isolation(client, lab, rival, hub):
    mine = create(client, lab).json()
    theirs = create(client, rival, headers=RIVAL).json()
    assert client.get(f"{BASE}/{mine['id']}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.post(f"{BASE}/{mine['id']}/stop", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(f"{BASE}/{theirs['id']}", params=q(lab), headers=DEV).status_code == 404
    assert client.get(BASE, params=q(lab), headers=RIVAL).status_code == 404
    assert [w["id"] for w in client.get(BASE, params=q(rival), headers=RIVAL).json()["items"]] == [theirs["id"]]


def test_service_must_be_enabled(client, lab, hub):
    client.put(f"/v1/projects/{lab['id']}/services", json={"services": ["models"]}, headers=ADMIN)
    r = create(client, lab)
    assert r.status_code == 403 and r.json()["error"]["code"] == "service_not_enabled"


# The real JupyterHub client against a stub hub

def test_jupyterhub_client_against_stub():
    state = {"servers": {}}
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers["authorization"] == "token hub-token"
        path = request.url.path
        if request.method == "POST" and path == "/hub/api/users/ana-123abc":
            return httpx.Response(409, json={"status": 409, "message": "User ana-123abc already exists"})
        if request.method == "POST" and path == "/hub/api/users/ana-123abc/servers/nb":
            state["servers"]["nb"] = {"name": "nb", "ready": False, "pending": "spawn", "url": "/user/ana-123abc/nb/",
                                      "user_options": json.loads(request.content), "last_activity": "2026-12-08T09:00:00.000000Z"}
            return httpx.Response(202)
        if request.method == "GET" and path == "/hub/api/users/ana-123abc":
            return httpx.Response(200, json={"name": "ana-123abc", "servers": state["servers"]})
        if request.method == "DELETE" and path == "/hub/api/users/ana-123abc/servers/nb":
            state["servers"].pop("nb", None)
            return httpx.Response(204)
        return httpx.Response(404)

    c = jh.JupyterHubClient("http://hub.test", token=lambda: "hub-token",
                            client=httpx.Client(base_url="http://hub.test/hub/api", transport=httpx.MockTransport(handler)))
    st = c.start("ana-123abc", "nb", {"profile": "gpu-1", "image": "quay.io/jupyter/pytorch-notebook:cuda12-python-3.11"})
    assert st.state == "starting"
    assert state["servers"]["nb"]["user_options"]["profile"] == "gpu-1"
    state["servers"]["nb"].update(ready=True, pending=None)
    st = c.status("ana-123abc", "nb")
    assert st.state == "running" and st.url == "/user/ana-123abc/nb/" and st.last_activity == datetime(2026, 12, 8, 9, tzinfo=timezone.utc).timestamp()
    c.stop("ana-123abc", "nb")
    assert c.status("ana-123abc", "nb").state == "stopped"
    assert [r.method for r in seen] == ["POST", "POST", "GET", "GET", "DELETE", "GET"]
