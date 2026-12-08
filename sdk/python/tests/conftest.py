"""Runs the real FastAPI app in-process with its mock adapters (the pattern of api/tests/conftest.py) so the SDK is
tested against the API itself, not a fake. Needs api/ and sdk/python on PYTHONPATH."""
import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "sdk-test.db")
os.environ["AUTH_MODE"] = "mock"
os.environ["RECONCILE_INTERVAL"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import products  # noqa: E402
from app.adapters import billing, evaluation, gateway, metering, orchestration, registry, serving, storage, training  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

from aicloud import Client  # noqa: E402

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
ADMIN_TOKEN = "dev:admin@harbourbank.test"
SERVICES = ["k8s", "slurm", "gpu_instances", "models", "inference", "serverless", "bare_metal"]


@pytest.fixture()
def http():
    Base.metadata.drop_all(engine)
    for mod in (orchestration, registry, serving, gateway, storage, training, evaluation, metering, billing):
        mod._instance = None
    products.reset_all()
    with TestClient(app) as c:
        yield c


def make_client(http, token=ADMIN_TOKEN, api_key=None):
    return Client("http://testserver", token=token, api_key=api_key, http_client=http)


@pytest.fixture()
def client_for(http):
    """client_for(token=..., api_key=...): another SDK client on the same in-process app."""
    return lambda token=ADMIN_TOKEN, api_key=None: make_client(http, token, api_key)


@pytest.fixture()
def sdk(http):
    return make_client(http)


@pytest.fixture()
def world(http, sdk):
    """Harbour Bank entitled to every service the SDK covers (an operator action), and a project `sdk-demo` on the seeded
    ready H200 cluster with 16 GPUs of quota."""
    org = sdk.organisation()["id"]
    r = http.put(f"/v1/internal/organisations/{org}/entitlements", json={"services": SERVICES}, headers=OPERATOR)
    assert r.status_code == 200, r.text
    cluster = next(c for c in sdk.projects.org_clusters() if c["name"] == "shared-serve")
    project = sdk.projects.create("sdk-demo", services=SERVICES, gpu_quota=16, cluster_id=cluster["id"])
    return {"org_id": org, "project": project, "cluster_id": cluster["id"]}
