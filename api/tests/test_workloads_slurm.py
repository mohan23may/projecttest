"""A2.1 Managed Slurm: clusters on Kubernetes through Slinky (mock), login node, shared filesystem, partitions,
jobs, accounting, and E7 (Slurm job usage appears in the ledger by tenant). The real slurmrestd client is tested
against recorded v0.0.40 JSON fixtures.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app import models
from app.adapters import metering as mt
from app.db import SessionLocal
from app.products.workloads.adapters import slurm as sl

from .conftest import ADMIN, DEV, OTHER
from .workloads_support import OPERATOR, RIVAL, VIEWER, Clock, lab, q, rival  # noqa: F401

FIXTURES = Path(__file__).parent / "fixtures" / "slurmrestd"
T0 = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc).timestamp()
SCRIPT = "#!/bin/bash\n#SBATCH --gres=gpu:4\nsrun python train.py\n"


@pytest.fixture()
def clock(client):
    c = Clock(T0)
    sl._instance = sl.MockSlurm(queued_seconds=60, running_seconds=3600, clock=c)
    mt._instance = mt.MockMetering(clock=c)
    return c


def make_cluster(client, project, headers=DEV, **extra):
    body = {"name": "hpc", "host_cluster_id": project["cluster_id"], **extra}
    return client.post("/v1/workloads/slurm/clusters", params=q(project), json=body, headers=headers)


def submit(client, project, cluster_id, headers=DEV, **extra):
    body = {"name": "pretrain", "script": SCRIPT, "nodes": 1, "gpus_per_node": 4, "time_limit_minutes": 120, **extra}
    return client.post(f"/v1/workloads/slurm/clusters/{cluster_id}/jobs", params=q(project), json=body, headers=headers)


def test_cluster_has_login_node_shared_fs_and_partitions(client, lab, clock):
    r = make_cluster(client, lab)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["status"] == "ready" and c["gpu_type"] == "H200"
    assert c["partitions"] == [{"name": "gpu", "nodes": 1, "gpus_per_node": 4, "max_time_minutes": 1440}]
    assert c["login"]["host"].startswith("login.hpc.") and c["login"]["ssh"].startswith("ssh -p 22 dev-")
    assert c["shared_fs"]["mount_path"] == "/shared" and lab["id"] in c["shared_fs"]["export"]
    calls = sl.get_slurm().calls
    assert calls[0][0] == "create_cluster" and calls[0][3] == c["shared_fs"]["export"]   # Slinky mounts the VAST export
    got = client.get(f"/v1/workloads/slurm/clusters/{c['id']}", params=q(lab), headers=DEV).json()
    assert got["live_partitions"][0]["name"] == "gpu"
    assert make_cluster(client, lab).status_code == 409                                 # name taken
    too_big = make_cluster(client, lab, name="big", partitions=[{"name": "gpu", "nodes": 2, "gpus_per_node": 8}])
    assert too_big.status_code == 422                                                   # host has only 4 GPUs


def test_host_cluster_must_be_ready_and_attached(client, lab, clock):
    org_admin_cluster = client.post("/v1/projects", json={"name": "pending", "services": ["slurm"], "gpu_quota": 0,
                                                          "new_cluster": {"name": "k-new", "type": "kubernetes",
                                                                          "gpu_type": "H100", "gpu_count": 8}},
                                    headers=ADMIN).json()
    pending_cluster = org_admin_cluster["clusters"][0]["id"]
    r = client.post("/v1/workloads/slurm/clusters", params=q(org_admin_cluster),
                    json={"name": "hpc", "host_cluster_id": pending_cluster}, headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"]["code"] == "cluster_not_ready"
    r = client.post("/v1/workloads/slurm/clusters", params=q(lab), json={"name": "hpc", "host_cluster_id": pending_cluster},
                    headers=DEV)
    assert r.status_code == 404                                                          # not attached to this project


def test_job_lifecycle_and_accounting(client, lab, clock):
    c = make_cluster(client, lab).json()
    r = submit(client, lab, c["id"])
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["state"] == "PENDING" and job["slurm_job_id"] and len(job["script_sha256"]) == 64
    assert "script" not in job                                                            # the script is not stored
    clock.t += 60 + 1800
    job = client.get(f"/v1/workloads/slurm/clusters/{c['id']}/jobs/{job['id']}", params=q(lab), headers=DEV).json()
    assert job["state"] == "RUNNING" and job["elapsed_seconds"] == 1800 and job["gpu_seconds"] == 1800 * 4
    clock.t += 3600
    items = client.get(f"/v1/workloads/slurm/clusters/{c['id']}/jobs", params=q(lab), headers=DEV).json()["items"]
    assert [(j["state"], j["elapsed_seconds"]) for j in items] == [("COMPLETED", 3600)]
    acct = client.get(f"/v1/workloads/slurm/clusters/{c['id']}/accounting", headers=DEV,
                      params=q(lab, **{"from": "2026-12-08T00:00:00Z", "to": "2026-12-09T00:00:00Z"})).json()
    assert acct["gpu_seconds"] == 3600 * 4 and acct["jobs"][0]["gpus"] == 4
    # Validation against the partition
    assert submit(client, lab, c["id"], nodes=2).status_code == 422
    assert submit(client, lab, c["id"], time_limit_minutes=5000).status_code == 422
    assert submit(client, lab, c["id"], partition="nope").status_code == 422
    assert submit(client, lab, c["id"], script="python x.py").status_code == 422


def test_cancel_and_delete(client, lab, clock):
    c = make_cluster(client, lab).json()
    job = submit(client, lab, c["id"]).json()
    assert client.delete(f"/v1/workloads/slurm/clusters/{c['id']}", params=q(lab), headers=DEV).status_code == 409
    r = client.post(f"/v1/workloads/slurm/clusters/{c['id']}/jobs/{job['id']}/cancel", params=q(lab), headers=DEV)
    assert r.status_code == 200 and r.json()["state"] == "CANCELLED"
    assert client.post(f"/v1/workloads/slurm/clusters/{c['id']}/jobs/{job['id']}/cancel", params=q(lab),
                       headers=DEV).status_code == 409
    r = client.delete(f"/v1/workloads/slurm/clusters/{c['id']}", params=q(lab), headers=DEV)
    assert r.status_code == 200 and r.json()["status"] == "deleted"
    assert sl.get_shared_fs().volumes[c["shared_fs"]["volume_id"]]["deleted"]
    assert client.get(f"/v1/workloads/slurm/clusters/{c['id']}", params=q(lab), headers=DEV).status_code == 404


def test_roles(client, lab, clock):
    assert make_cluster(client, lab, headers=VIEWER).status_code == 403
    c = make_cluster(client, lab).json()
    assert client.get("/v1/workloads/slurm/clusters", params=q(lab), headers=VIEWER).status_code == 200
    assert submit(client, lab, c["id"], headers=VIEWER).status_code == 403


def test_tenant_isolation(client, lab, rival, clock):
    mine = make_cluster(client, lab).json()
    job = submit(client, lab, mine["id"]).json()
    theirs = make_cluster(client, rival, headers=RIVAL).json()
    # The other organisation cannot reach the project, the cluster or the job, by any id combination.
    assert client.get("/v1/workloads/slurm/clusters", params=q(lab), headers=RIVAL).status_code == 404
    assert client.get(f"/v1/workloads/slurm/clusters/{mine['id']}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(f"/v1/workloads/slurm/clusters/{mine['id']}/jobs/{job['id']}", params=q(rival),
                      headers=RIVAL).status_code == 404
    assert client.get(f"/v1/workloads/slurm/clusters/{theirs['id']}", params=q(lab), headers=DEV).status_code == 404
    assert [c["id"] for c in client.get("/v1/workloads/slurm/clusters", params=q(rival), headers=RIVAL).json()["items"]] == [theirs["id"]]
    assert client.get("/v1/workloads/slurm/clusters", params=q(lab), headers=OTHER).status_code == 404
    # A host cluster of another organisation cannot be used
    r = client.post("/v1/workloads/slurm/clusters", params=q(lab), json={"name": "xx", "host_cluster_id": rival["cluster_id"]},
                    headers=DEV)
    assert r.status_code == 404


def test_e7_slurm_usage_in_ledger_by_tenant(client, lab, rival, clock):
    """E7: Slurm job and accounting - job usage in the ledger by tenant."""
    mine = make_cluster(client, lab).json()
    job = submit(client, lab, mine["id"]).json()                                  # 1 node x 4 GPUs
    theirs = make_cluster(client, rival, headers=RIVAL).json()
    submit(client, rival, theirs["id"], headers=RIVAL, nodes=1, gpus_per_node=8)   # 8 GPUs on their cluster
    clock.t += 60 + 3600 + 10                                                     # both run for an hour and complete
    r = client.post("/v1/internal/usage/collect", json={"from": "2026-12-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"},
                    headers=OPERATOR)
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        rows = list(db.scalars(select(models.UsageEvent).where(models.UsageEvent.service_key == "slurm")))
    by_org = {(e.organisation_id, e.project_id, e.resource_id, e.sku): float(e.quantity) for e in rows}
    assert by_org == {(lab["organisation_id"], lab["id"], job["id"], "gpu.H200.slurm"): 3600 * 4,
                      (rival["organisation_id"], rival["id"], next(iter(_job_ids(rival["id"]))), "gpu.H100.slurm"): 3600 * 8}
    window = {"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}
    mine_view = client.get("/v1/usage", params=q(lab, **window), headers=ADMIN).json()
    slurm_lines = [l for l in mine_view["lines"] if l["service_key"] == "slurm"]
    assert [(l["quantity"], l["unit"], l["resource_id"]) for l in slurm_lines] == [(14400, "GPU-seconds", job["id"])]
    assert slurm_lines[0]["amount"] == pytest.approx(4 * 3.50)                    # rated by the mock billing platform
    theirs_view = client.get("/v1/usage", params=q(rival, **window), headers=RIVAL).json()
    assert [l["quantity"] for l in theirs_view["lines"] if l["service_key"] == "slurm"] == [28800]
    # Collecting again changes nothing (idempotent event ids)
    client.post("/v1/internal/usage/collect", json={"from": "2026-12-01T00:00:00Z", "to": "2027-01-01T00:00:00Z"}, headers=OPERATOR)
    with SessionLocal() as db:
        assert len(list(db.scalars(select(models.UsageEvent).where(models.UsageEvent.service_key == "slurm")))) == 2


def test_job_run_on_the_login_node_is_billed_to_the_cluster_project(client, lab, clock):
    """A job submitted with sbatch on the login node has no console row; it is still the cluster's project's usage."""
    c = make_cluster(client, lab).json()
    from app.products.workloads.adapters.slurm import SlurmJobSpec
    adapter = sl.get_slurm()
    adapter.submit_job(f"slinky-{c['id'][:8]}", SlurmJobSpec("not-a-console-job", "adhoc", SCRIPT, "gpu", 1, 2, 60, "dev"))
    clock.t += 60 + 3600
    lines = mt.get_metering().compute_usage(lab["organisation_id"], datetime(2026, 12, 1, tzinfo=timezone.utc),
                                            datetime(2026, 12, 31, tzinfo=timezone.utc)).lines
    slurm_lines = [l for l in lines if l.service_key == "slurm"]
    assert [(l.project_id, l.quantity) for l in slurm_lines] == [(lab["id"], 3600 * 2)]
    assert slurm_lines[0].resource_id.startswith(f"slurm:{c['id']}:")


def _job_ids(project_id):
    from app.products.workloads.tables import SlurmJob
    with SessionLocal() as db:
        return list(db.scalars(select(SlurmJob.id).where(SlurmJob.project_id == project_id)))


# The real slurmrestd client, against recorded v0.0.40 responses

def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class Recorder:
    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.path)
        if key not in self.routes:
            return httpx.Response(404, json={"errors": [{"error_number": 1, "description": "no route"}]})
        status, name = self.routes[key]
        return httpx.Response(status, json=fixture(name))


def rest_client(routes):
    rec = Recorder(routes)
    client = sl.SlurmRestClient("http://slurmrestd:6820", token=lambda: "jwt-for-test",
                                client=httpx.Client(base_url="http://slurmrestd:6820", transport=httpx.MockTransport(rec)))
    return client, rec


def test_rest_client_submit_state_cancel_and_accounting():
    v = "v0.0.40"
    c, rec = rest_client({("POST", f"/slurm/{v}/job/submit"): (200, "job_submit.json"),
                          ("GET", f"/slurm/{v}/job/4242"): (200, "job_running.json"),
                          ("DELETE", f"/slurm/{v}/job/4242"): (200, "job_submit.json"),
                          ("GET", f"/slurm/{v}/partitions"): (200, "partitions.json"),
                          ("GET", f"/slurmdb/{v}/jobs"): (200, "slurmdb_jobs.json")})
    job_id = c.submit_job("x", sl.SlurmJobSpec("job-abc", "pretrain", SCRIPT, "gpu", 2, 8, 60, "dev-1a2b3c"))
    assert job_id == 4242
    sent = json.loads(rec.requests[0].content)["job"]
    assert sent["script"] == SCRIPT and sent["nodes"] == "2" and sent["tres_per_node"] == "gres/gpu:8"
    assert sent["time_limit"] == {"set": True, "infinite": False, "number": 60} and sent["comment"] == "console:job-abc"
    assert rec.requests[0].headers["X-SLURM-USER-TOKEN"] == "jwt-for-test" and rec.requests[0].headers["X-SLURM-USER-NAME"] == "slurm"
    st = c.job_state("x", 4242)
    assert st.state == "RUNNING" and st.start == 1765180800 and st.end is None
    c.cancel_job("x", 4242)
    assert rec.requests[-1].method == "DELETE"
    assert c.partitions("x") == [{"name": "gpu", "nodes": 4, "gpus_per_node": 8, "max_time_minutes": 1440}]
    recs = c.accounting("x", 1765180000, 1765190000)
    assert rec.requests[-1].url.params["start_time"] == "1765180000"
    assert [(r.job_id, r.state, r.elapsed, r.gpus, r.comment, r.end) for r in recs] == [
        (4242, "COMPLETED", 3600, 16, "console:job-abc", 1765184400), (4243, "RUNNING", 600, 8, "", None)]


def test_rest_client_completed_state_and_errors():
    v = "v0.0.40"
    c, _ = rest_client({("GET", f"/slurm/{v}/job/4242"): (200, "job_completed.json"),
                        ("POST", f"/slurm/{v}/job/submit"): (500, "error_invalid_partition.json")})
    st = c.job_state("x", 4242)
    assert (st.state, st.elapsed, st.end) == ("COMPLETED", 3600, 1765184400)
    with pytest.raises(sl.SlurmError, match="Invalid partition"):
        c.submit_job("x", sl.SlurmJobSpec("j", "n", SCRIPT, "bad", 1, 1, 10, "u"))
    with pytest.raises(NotImplementedError, match="Rafay"):
        c.create_cluster(None)
    with pytest.raises(NotImplementedError, match="VAST"):
        sl.NotBuiltVast().create_volume("o", "p", "n", 1)


# ------------------------------------------------------------------ Slurm account and QOS per tenant (project)

def test_each_project_gets_its_own_account_and_gpu_qos(client, lab, rival, clock):
    c = make_cluster(client, lab).json()
    mock = sl.get_slurm()
    t = sl.tenant_accounting("", lab["id"], 0)                                          # names depend on the project only
    ext = next(k for k, v in mock.clusters.items() if v["spec"].cluster_id == c["id"])
    calls = [x for x in mock.calls if x[0] == "ensure_tenant"]
    assert len(calls) == 1 and calls[0][2] == t.account and calls[0][3] == t.qos
    quota = client.get(f"/v1/projects/{lab['id']}", headers=ADMIN).json()["gpu_quota"]
    assert mock.clusters[ext]["qos"] == {t.qos: {"gres/gpu": quota}}                     # GrpTRES = the project quota
    job = submit(client, lab, c["id"]).json()
    spec = mock.clusters[ext]["jobs"][job["slurm_job_id"]]["spec"]
    assert (spec.account, spec.qos) == (t.account, t.qos)
    assert (t.account, spec.user, t.qos) in mock.clusters[ext]["associations"]
    # a job with no association to the account is refused, as slurmctld does with AccountingStorageEnforce=associations
    with pytest.raises(sl.SlurmError):
        mock.submit_job(ext, sl.SlurmJobSpec("x", "x", SCRIPT, "gpu", 1, 1, 10, "someone-else", t.account, t.qos))
    # another tenant's project gets another account
    assert sl.tenant_accounting("o", rival["id"], 0).account != t.account


def test_rest_client_creates_qos_account_and_association_in_v0_0_40_shape():
    v = "v0.0.40"
    c, rec = rest_client({("POST", f"/slurmdb/{v}/qos/"): (200, "slurmdb_ok.json"),
                          ("POST", f"/slurmdb/{v}/accounts/"): (200, "slurmdb_ok.json"),
                          ("POST", f"/slurmdb/{v}/associations/"): (200, "slurmdb_ok.json"),
                          ("POST", f"/slurm/{v}/job/submit"): (200, "job_submit.json")})
    t = sl.TenantAccounting("pabc123", "pabc123-gpu", "org-1", 16)
    c.ensure_tenant("x", t)
    c.ensure_user("x", t, "dev-1a2b3c")
    c.submit_job("x", sl.SlurmJobSpec("job-abc", "pretrain", SCRIPT, "gpu", 2, 8, 60, "dev-1a2b3c", t.account, t.qos))
    bodies = [(r.url.path, json.loads(r.content)) for r in rec.requests]
    assert bodies[0] == (f"/slurmdb/{v}/qos/", {"qos": [{"name": "pabc123-gpu", "description": "GPU quota of pabc123", "limits": {
        "max": {"tres": {"total": [{"type": "gres", "name": "gpu", "count": 16}]}}}}]})
    assert bodies[1] == (f"/slurmdb/{v}/accounts/", {"accounts": [{"name": "pabc123", "description": "console project",
                                                                    "organization": "org-1"}]})
    assert bodies[2] == (f"/slurmdb/{v}/associations/", {"associations": [{"account": "pabc123", "user": "dev-1a2b3c",
                                                                            "qos": ["pabc123-gpu"], "default": {"qos": "pabc123-gpu"}}]})
    job = bodies[3][1]["job"]
    assert (job["account"], job["qos"]) == ("pabc123", "pabc123-gpu")
