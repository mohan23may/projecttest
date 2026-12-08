"""Drives the CLI against the real FastAPI app in-process with mock adapters (pattern of api/tests/conftest.py).
Needs api/, sdk/python and cli/ on PYTHONPATH."""
import io
import json
import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "cli-test.db")
os.environ["AUTH_MODE"] = "mock"
os.environ["RECONCILE_INTERVAL"] = "0"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import products  # noqa: E402
from app.adapters import billing, evaluation, gateway, metering, orchestration, registry, serving, storage, training  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

from aicloud_cli.main import main  # noqa: E402

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
SERVICES = ["k8s", "slurm", "gpu_instances", "models", "inference", "serverless", "bare_metal"]


@pytest.fixture()
def http():
    Base.metadata.drop_all(engine)
    for mod in (orchestration, registry, serving, gateway, storage, training, evaluation, metering, billing):
        mod._instance = None
    products.reset_all()
    with TestClient(app) as c:
        yield c


class Cli:
    """Runs `aicloud ...` in-process. The environment is explicit, so nothing leaks in from the shell."""

    def __init__(self, http, tmp_path):
        self.http = http
        self.env = {"AICLOUD_CONFIG": str(tmp_path / "config.json"), "AICLOUD_TOKEN": "dev:admin@harbourbank.test",
                    "AICLOUD_API_URL": "http://testserver"}

    def __call__(self, *argv, stdin="", env=None):
        out, err = io.StringIO(), io.StringIO()
        code = main(list(argv), http_client=self.http, env={**self.env, **(env or {})}, stdout=out, stderr=err,
                    stdin=io.StringIO(stdin))
        return code, out.getvalue(), err.getvalue()

    def json(self, *argv, **kw):
        code, out, err = self(*argv, "-o", "json", **kw)
        assert code == 0, err
        return json.loads(out)


@pytest.fixture()
def cli(http, tmp_path):
    return Cli(http, tmp_path)


@pytest.fixture()
def project(http, cli):
    """Harbour Bank entitled to everything the CLI covers, and a project `cli-demo` on the seeded ready H200 cluster."""
    org = http.get("/v1/organisation", headers={"Authorization": "Bearer dev:admin@harbourbank.test"}).json()["id"]
    assert http.put(f"/v1/internal/organisations/{org}/entitlements", json={"services": SERVICES},
                    headers=OPERATOR).status_code == 200
    cluster = next(c for c in http.get("/v1/clusters", headers={"Authorization": "Bearer dev:admin@harbourbank.test"}).json()
                   if c["name"] == "shared-serve")
    r = http.post("/v1/projects", json={"name": "cli-demo", "gpu_quota": 16, "services": SERVICES,
                                        "cluster_id": cluster["id"]},
                  headers={"Authorization": "Bearer dev:admin@harbourbank.test"})
    assert r.status_code == 201, r.text
    return {**r.json(), "cluster_id": cluster["id"]}
