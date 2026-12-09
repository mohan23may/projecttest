import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["AUTH_MODE"] = "mock"
os.environ["RECONCILE_INTERVAL"] = "0"   # tests drive the reconciler themselves

import pytest
from fastapi.testclient import TestClient

from app.adapters import billing, evaluation, gateway, metering, orchestration, registry, serving, storage, training
from app import auth, products, ratelimit
from app.db import Base, engine
from app.main import app


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    orchestration._instance = None
    registry._instance = None
    serving._instance = None
    gateway._instance = None
    storage._instance = None
    training._instance = None
    evaluation._instance = None
    metering._instance = None
    billing._instance = None
    products.reset_all()
    ratelimit.limiter.reset()
    auth._seen_sessions.clear()
    with TestClient(app) as c:
        yield c


def as_user(email):
    return {"Authorization": f"Bearer dev:{email}"}


ADMIN = as_user("admin@harbourbank.test")
DEV = as_user("dev@harbourbank.test")
APP = as_user("app@harbourbank.test")
OTHER = as_user("admin@other.test")


@pytest.fixture()
def project(client):
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    cluster = client.get("/v1/clusters", headers=ADMIN).json()[0]
    body = {"name": "demo-prod", "environment": "production", "cluster_id": cluster["id"], "gpu_quota": 8,
            "services": ["k8s", "models", "inference"],
            "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
                       {"principal_type": "group", "principal_id": groups["Applications"], "role": "inference_user", "services": ["inference"]}]}
    r = client.post("/v1/projects", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()
