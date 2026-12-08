"""Shared helpers for the test_inference_* files (programme document section 7 and 14.3)."""
from datetime import datetime, timezone

import pytest

from app.adapters import gateway as gw, metering as mt, serving as sv

from .conftest import ADMIN, DEV

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
T0 = datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc).timestamp()
BASE = "/v1/inference"


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


@pytest.fixture()
def clock(client):
    c = Clock()
    gw.get_gateway().clock = c
    sv.get_serving().clock = c
    mt._instance = mt.MockMetering(clock=c)
    return c


def q(project, **extra):
    return {"project_id": project["id"], **extra}


def new_key(client, project, headers=DEV, name="app"):
    r = client.post("/v1/api-keys", params=q(project), json={"name": name}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def bearer(key):
    return {"Authorization": f"Bearer {key['secret']}"}


def signup(client, project, headers=ADMIN):
    r = client.post(f"{BASE}/serverless/signup", params=q(project), json={"accept_terms": True}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def chat(client, key, model="llama-3.1-8b-instruct", text="Hello there", **body):
    return client.post(f"{BASE}/chat/completions", headers=bearer(key),
                       json={"model": model, "messages": [{"role": "user", "content": text}], **body})


def collect(client):
    r = client.post("/v1/internal/usage/collect", json={"from": "2026-11-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"},
                    headers=OPERATOR)
    assert r.status_code == 200, r.text


def rival(client, services=("inference", "serverless", "models")):
    """A second organisation with its own project, admin and key."""
    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 8, "admin_email": "admin@rival.test"},
                      headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": list(services)}, headers=OPERATOR)
    headers = {"Authorization": "Bearer dev:admin@rival.test"}
    p = client.post("/v1/projects", json={"name": "rival-lab", "services": list(services)}, headers=headers)
    assert p.status_code == 201, p.text
    return {"org": org, "project": p.json(), "headers": headers, "key": new_key(client, p.json(), headers)}


def catalogue_version(client, project, name="llama-3.1-8b-instruct", headers=DEV):
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=headers).json()["items"]
    return next(m for m in items if m["name"] == name)["latest_version"]["id"]


def dedicated(client, project, name="chat", headers=DEV):
    """A dedicated endpoint serving the Llama 3.1 8B catalogue model."""
    ep = client.post("/v1/endpoints", params=q(project), json={"name": name, "gpu_type": "H200"}, headers=headers).json()
    r = client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(project),
                    json={"model_version_id": catalogue_version(client, project, headers=headers)}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def org_id(client, headers=ADMIN):
    return client.get("/v1/organisation", headers=headers).json()["id"]
