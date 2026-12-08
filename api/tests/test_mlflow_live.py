"""The MLflow registry adapter against a real MLflow server. Skipped unless MLFLOW_LIVE_URI is set, for example:

    mlflow server --host 127.0.0.1 --port 5000
    MLFLOW_LIVE_URI=http://127.0.0.1:5000 pytest tests/test_mlflow_live.py
"""
import os
import uuid

import httpx
import pytest

from app.adapters import registry
from app.adapters.registry import MlflowRegistry, RegistryError

from .conftest import ADMIN, DEV

URI = os.getenv("MLFLOW_LIVE_URI")
pytestmark = pytest.mark.skipif(not URI, reason="set MLFLOW_LIVE_URI to run against a real MLflow server")


def mlflow_get(path, **params):
    return httpx.get(f"{URI}/api/2.0/mlflow/{path}", params=params, timeout=10).json()


def test_adapter_against_real_mlflow():
    reg = MlflowRegistry(URI)
    name = f"live-test.{uuid.uuid4().hex[:8]}"
    reg.create_model(name)
    reg.create_model(name)                                     # already exists: tolerated
    v1 = reg.register_version(name, "s3://bucket/adapter-v1", {"kind": "lora", "job_id": "j1"})
    v2 = reg.register_version(name, "s3://bucket/adapter-v2", {"kind": "lora"})
    assert (v1, v2) == (1, 2)
    reg.set_stage(name, 2, "candidate")
    mv = mlflow_get("model-versions/get", name=name, version="2")["model_version"]
    tags = {t["key"]: t["value"] for t in mv.get("tags", [])}
    assert mv["source"] == "s3://bucket/adapter-v2" and tags["console.stage"] == "candidate" and tags["kind"] == "lora"
    with pytest.raises(RegistryError):
        reg.register_version(f"missing.{uuid.uuid4().hex[:8]}", "s3://bucket/x", {})


def test_console_flow_writes_to_real_mlflow(client, project):
    """The console with REGISTRY_ADAPTER=mlflow: a model and a version created through the API appear in MLflow."""
    registry._instance = MlflowRegistry(URI)
    name = f"bot-{uuid.uuid4().hex[:6]}"
    model = client.post("/v1/models", params={"project_id": project["id"]}, json={"name": name}, headers=DEV).json()
    v = client.post(f"/v1/models/{model['id']}/versions", params={"project_id": project["id"]},
                    json={"artifact_uri": "s3://harbour/bot/v1", "kind": "lora"}, headers=DEV)
    assert v.status_code == 201, v.text
    found = mlflow_get("registered-models/get", name=f"{project['id']}.{name}")["registered_model"]
    latest = found["latest_versions"][0]
    assert latest["source"] == "s3://harbour/bot/v1"
    assert v.json()["registry_version"] == int(latest["version"])


def test_stage_changes_reach_real_mlflow(client, project):
    registry._instance = MlflowRegistry(URI)
    q = {"project_id": project["id"]}
    name = f"bot-{uuid.uuid4().hex[:6]}"
    client.patch(f"/v1/projects/{project['id']}", json={"require_eval_gate": False}, headers=ADMIN)
    model = client.post("/v1/models", params=q, json={"name": name}, headers=DEV).json()
    v = client.post(f"/v1/models/{model['id']}/versions", params=q, json={"artifact_uri": "s3://harbour/bot/v1"}, headers=DEV).json()
    ep = client.post("/v1/endpoints", params=q, json={"name": "live-test", "gpu_type": "H200"}, headers=DEV).json()
    assert client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q, json={"model_version_id": v["id"]}, headers=DEV).status_code == 200
    mv = mlflow_get("model-versions/get", name=f"{project['id']}.{name}", version=str(v["registry_version"]))["model_version"]
    assert {t["key"]: t["value"] for t in mv["tags"]}["console.stage"] == "live"
