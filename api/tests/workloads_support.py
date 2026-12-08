"""Shared fixtures for the AI workloads tests (test_workloads_*.py)."""
import pytest
from sqlalchemy import update

from app import models
from app.db import SessionLocal

from .conftest import ADMIN, as_user

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
WORKLOAD_SERVICES = ["k8s", "slurm", "jobs", "workspaces", "models", "inference", "retrieval"]
RIVAL = as_user("admin@rival.test")
VIEWER = as_user("viewer@harbourbank.test")


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def q(project, **extra):
    return {"project_id": project["id"], **extra}


def entitle(client, headers, services=WORKLOAD_SERVICES):
    org = client.get("/v1/organisation", headers=headers).json()["id"]
    r = client.put(f"/v1/internal/organisations/{org}/entitlements", json={"services": services}, headers=OPERATOR)
    assert r.status_code == 200, r.text
    return org


def mark_ready(cluster_id):
    """Plays Rafay finishing a cluster (the mock orchestration leaves new clusters `provisioning`)."""
    with SessionLocal() as db:
        db.execute(update(models.Cluster).where(models.Cluster.id == cluster_id).values(status="ready"))
        db.commit()


@pytest.fixture()
def lab(client):
    """An Harbour Bank project with every AI workloads service on the ready 4 x H200 sample cluster. ML engineering are
    developers; a viewer group is added."""
    org_id = entitle(client, ADMIN)
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=ADMIN).json()}
    viewers = client.post("/v1/groups", json={"name": "Viewers", "member_emails": []}, headers=ADMIN).json()
    with SessionLocal() as db:                   # a viewer user in the Viewers group
        org = db.get(models.Group, viewers["id"]).organisation_id
        u = models.User(organisation_id=org, email="viewer@harbourbank.test")
        db.add(u)
        db.flush()
        db.add(models.GroupMember(group_id=viewers["id"], user_id=u.id))
        db.commit()
    cluster = next(c for c in client.get("/v1/clusters", headers=ADMIN).json() if c["name"] == "shared-serve")
    body = {"name": "ai-lab", "environment": "development", "cluster_id": cluster["id"], "gpu_quota": 16,
            "services": WORKLOAD_SERVICES,
            "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "developer"},
                       {"principal_type": "group", "principal_id": viewers["id"], "role": "viewer"}]}
    r = client.post("/v1/projects", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    return {**r.json(), "cluster_id": cluster["id"], "organisation_id": org_id}


@pytest.fixture()
def rival(client):
    """A second organisation with the same services and its own ready cluster."""
    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 16,
                                                           "admin_email": "admin@rival.test"}, headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": WORKLOAD_SERVICES}, headers=OPERATOR)
    p = client.post("/v1/projects", json={"name": "lab", "gpu_quota": 16, "services": WORKLOAD_SERVICES,
                                          "new_cluster": {"name": "rk8s", "type": "kubernetes", "gpu_type": "H100",
                                                          "gpu_count": 8}}, headers=RIVAL)
    assert p.status_code == 201, p.text
    p = p.json()
    cluster_id = p["clusters"][0]["id"]
    mark_ready(cluster_id)
    return {**p, "cluster_id": cluster_id, "organisation_id": org["id"]}
