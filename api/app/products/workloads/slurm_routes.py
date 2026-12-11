"""Managed Slurm (A2.1): Slurm clusters run by Slinky on the project's Kubernetes cluster, a login node, a shared
filesystem mounted at /shared, partitions, batch jobs and job accounting. Part of the `slurm` service.

Usage is not counted here: the workloads usage source (usage.py) reads Slurm accounting (slurmdbd) and reports
elapsed x allocated GPUs to the metering system (E7).
"""
import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import permissions as perm
from ...auth import current_user
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from . import schemas
from .adapters.slurm import (TERMINAL, Partition, SlurmAdapter, SlurmClusterSpec, SlurmJobSpec, SharedFsAdapter,
                             get_shared_fs, get_slurm, tenant_accounting)
from .common import attached_kubernetes, iso, load, ts, unix_name
from .tables import SlurmCluster, SlurmJob

router = APIRouter(prefix="/v1/workloads/slurm")
SERVICE = "slurm"
ACTIVE = ("PENDING", "RUNNING", "CONFIGURING", "COMPLETING", "SUSPENDED")


def cluster_out(c: SlurmCluster, user_email: str | None = None) -> dict:
    login = None
    if c.login_host:
        who = unix_name(user_email) if user_email else "<user>"
        login = {"host": c.login_host, "port": c.login_port, "ssh": f"ssh -p {c.login_port} {who}@{c.login_host}"}
    return {"id": c.id, "project_id": c.project_id, "name": c.name, "host_cluster_id": c.host_cluster_id,
            "gpu_type": c.gpu_type, "partitions": c.partitions, "status": c.status, "login": login,
            "shared_fs": c.shared_fs, "created_at": iso(c.created_at), "created_by": c.created_by}


def job_out(j: SlurmJob) -> dict:
    gpus = j.nodes * j.gpus_per_node
    return {"id": j.id, "cluster_id": j.cluster_id, "name": j.name, "partition": j.partition, "nodes": j.nodes,
            "gpus_per_node": j.gpus_per_node, "gpus": gpus, "time_limit_minutes": j.time_limit_minutes,
            "slurm_job_id": j.slurm_job_id, "state": j.state, "elapsed_seconds": j.elapsed_seconds,
            "gpu_seconds": j.elapsed_seconds * gpus, "script_sha256": j.script_sha256, "script_bytes": j.script_bytes,
            "started_at": iso(j.started_at), "ended_at": iso(j.ended_at), "created_at": iso(j.created_at),
            "created_by": j.created_by}


def _cluster(db, project, cluster_id) -> SlurmCluster:
    c = load(db, SlurmCluster, cluster_id, project, "Slurm cluster")
    if c.status == "deleted":
        perm.deny("not_found", "Slurm cluster not found", 404)
    return c


def refresh(slurm: SlurmAdapter, c: SlurmCluster, j: SlurmJob) -> None:
    if j.state not in ACTIVE or j.slurm_job_id is None:
        return
    st = slurm.job_state(c.external_id, j.slurm_job_id)
    j.state, j.elapsed_seconds = st.state, st.elapsed
    j.started_at = j.started_at or ts(st.start)
    j.ended_at = j.ended_at or (ts(st.end) if st.state in TERMINAL else None)


@router.post("/clusters", status_code=201)
def create_cluster(project_id: str, body: schemas.SlurmClusterIn, user=Depends(current_user), db: Session = Depends(get_db),
                   slurm: SlurmAdapter = Depends(get_slurm), fs: SharedFsAdapter = Depends(get_shared_fs)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    host, namespace = attached_kubernetes(db, project, body.host_cluster_id)
    if db.scalar(select(SlurmCluster.id).where(SlurmCluster.organisation_id == project.organisation_id,
                                               SlurmCluster.project_id == project.id, SlurmCluster.name == body.name)):
        perm.deny("already_exists", "A Slurm cluster with this name exists in the project", 409)
    if body.partitions:
        parts = [p.model_dump() for p in body.partitions]
    else:
        per_node = min(8, host.gpu_count)
        parts = [{"name": "gpu", "nodes": max(1, host.gpu_count // max(per_node, 1)), "gpus_per_node": per_node,
                  "max_time_minutes": 24 * 60}]
    if len({p["name"] for p in parts}) != len(parts):
        perm.deny("invalid_request", "Partition names must be unique", 422)
    if sum(p["nodes"] * p["gpus_per_node"] for p in parts) > host.gpu_count:
        perm.deny("invalid_request", f"Partitions need more GPUs than {host.name} has ({host.gpu_count})", 422)
    c = SlurmCluster(organisation_id=project.organisation_id, project_id=project.id, host_cluster_id=host.id, name=body.name,
                     gpu_type=host.gpu_type, partitions=parts, created_by=user.email)
    db.add(c)
    db.flush()
    vol = fs.create_volume(project.organisation_id, project.id, body.name, body.shared_fs_gb)
    c.shared_fs = {**vol, "size_gb": body.shared_fs_gb}
    info = slurm.create_cluster(SlurmClusterSpec(project.organisation_id, project.id, c.id, body.name,
                                                 host.rafay_cluster_id or host.id, namespace, host.gpu_type,
                                                 tuple(Partition(**p) for p in parts), vol["export"]))
    c.external_id, c.status, c.login_host, c.login_port = info.external_id, info.status, info.login_host, info.login_port
    slurm.ensure_tenant(c.external_id, tenant_accounting(project.organisation_id, project.id, project.gpu_quota))
    audit(db, user, "slurm_cluster.create", c.id, {"after": {"name": c.name, "host_cluster_id": host.id, "partitions": parts}})
    db.commit()
    return cluster_out(c, user.email)


@router.get("/clusters")
def list_clusters(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                  user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = select(SlurmCluster).where(SlurmCluster.organisation_id == user.organisation_id, SlurmCluster.project_id == project.id,
                                   SlurmCluster.status != "deleted").order_by(SlurmCluster.name, SlurmCluster.id)
    return page(db, q, limit, cursor, lambda c: cluster_out(c, user.email))


@router.get("/clusters/{cluster_id}")
def get_cluster(cluster_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                slurm: SlurmAdapter = Depends(get_slurm)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    c = _cluster(db, project, cluster_id)
    out = cluster_out(c, user.email)
    out["live_partitions"] = slurm.partitions(c.external_id)     # as slurmctld reports them
    return out


@router.delete("/clusters/{cluster_id}")
def delete_cluster(cluster_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                   slurm: SlurmAdapter = Depends(get_slurm), fs: SharedFsAdapter = Depends(get_shared_fs)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    c = _cluster(db, project, cluster_id)
    jobs = list(db.scalars(select(SlurmJob).where(SlurmJob.organisation_id == project.organisation_id, SlurmJob.cluster_id == c.id,
                                                  SlurmJob.state.in_(ACTIVE))))
    for j in jobs:
        refresh(slurm, c, j)
    if any(j.state in ACTIVE for j in jobs):
        db.commit()
        perm.deny("jobs_active", "Cancel or wait for the cluster's jobs first", 409)
    slurm.delete_cluster(c.external_id)
    if c.shared_fs:
        fs.delete_volume(c.shared_fs["volume_id"])
    c.status, c.deleted_at = "deleted", datetime.now(timezone.utc)
    audit(db, user, "slurm_cluster.delete", c.id)
    db.commit()
    return cluster_out(c)


@router.post("/clusters/{cluster_id}/jobs", status_code=201)
def submit_job(cluster_id: str, project_id: str, body: schemas.SlurmJobIn, user=Depends(current_user),
               db: Session = Depends(get_db), slurm: SlurmAdapter = Depends(get_slurm)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    c = _cluster(db, project, cluster_id)
    if c.status != "ready":
        perm.deny("cluster_not_ready", f"Slurm cluster is {c.status}", 409)
    part = next((p for p in c.partitions if p["name"] == (body.partition or c.partitions[0]["name"])), None)
    if part is None:
        perm.deny("invalid_request", f"No partition {body.partition}", 422)
    if body.nodes > part["nodes"] or body.gpus_per_node > part["gpus_per_node"]:
        perm.deny("invalid_request", f"Partition {part['name']} has {part['nodes']} nodes with {part['gpus_per_node']} GPUs each", 422)
    if body.time_limit_minutes > part["max_time_minutes"]:
        perm.deny("invalid_request", f"Partition {part['name']} allows at most {part['max_time_minutes']} minutes", 422)
    if not body.script.startswith("#!"):
        perm.deny("invalid_request", "A batch script starts with #! (for example #!/bin/bash)", 422)
    raw = body.script.encode()
    j = SlurmJob(organisation_id=project.organisation_id, project_id=project.id, cluster_id=c.id, name=body.name,
                 partition=part["name"], nodes=body.nodes, gpus_per_node=body.gpus_per_node,
                 time_limit_minutes=body.time_limit_minutes, script_sha256=hashlib.sha256(raw).hexdigest(),
                 script_bytes=len(raw), created_by=user.email)
    db.add(j)
    db.flush()
    tenant = tenant_accounting(project.organisation_id, project.id, project.gpu_quota)
    slurm.ensure_user(c.external_id, tenant, unix_name(user.email))
    j.slurm_job_id = slurm.submit_job(c.external_id, SlurmJobSpec(j.id, body.name, body.script, part["name"], body.nodes,
                                                                  body.gpus_per_node, body.time_limit_minutes,
                                                                  unix_name(user.email), tenant.account, tenant.qos))
    refresh(slurm, c, j)
    audit(db, user, "slurm_job.submit", j.id, {"after": {"cluster_id": c.id, "slurm_job_id": j.slurm_job_id,
                                                         "nodes": j.nodes, "gpus_per_node": j.gpus_per_node}})
    db.commit()
    return job_out(j)


@router.get("/clusters/{cluster_id}/jobs")
def list_jobs(cluster_id: str, project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
              user=Depends(current_user), db: Session = Depends(get_db), slurm: SlurmAdapter = Depends(get_slurm)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    c = _cluster(db, project, cluster_id)
    base = select(SlurmJob).where(SlurmJob.organisation_id == user.organisation_id, SlurmJob.project_id == project.id,
                                  SlurmJob.cluster_id == c.id)
    for j in db.scalars(base.where(SlurmJob.state.in_(ACTIVE))):
        refresh(slurm, c, j)
    db.commit()
    return page(db, base.order_by(SlurmJob.created_at.desc(), SlurmJob.id), limit, cursor, job_out)


@router.get("/clusters/{cluster_id}/jobs/{job_id}")
def get_job(cluster_id: str, job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
            slurm: SlurmAdapter = Depends(get_slurm)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    c = _cluster(db, project, cluster_id)
    j = load(db, SlurmJob, job_id, project, "Slurm job", cluster_id=c.id)
    refresh(slurm, c, j)
    db.commit()
    return job_out(j)


@router.post("/clusters/{cluster_id}/jobs/{job_id}/cancel")
def cancel_job(cluster_id: str, job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
               slurm: SlurmAdapter = Depends(get_slurm)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    c = _cluster(db, project, cluster_id)
    j = load(db, SlurmJob, job_id, project, "Slurm job", cluster_id=c.id)
    refresh(slurm, c, j)
    if j.state not in ACTIVE:
        perm.deny("not_cancellable", f"Job is {j.state}", 409)
    slurm.cancel_job(c.external_id, j.slurm_job_id)
    refresh(slurm, c, j)
    audit(db, user, "slurm_job.cancel", j.id, {"after": {"state": j.state}})
    db.commit()
    return job_out(j)


@router.get("/clusters/{cluster_id}/accounting")
def accounting(cluster_id: str, project_id: str, start: datetime = Query(alias="from"), end: datetime = Query(alias="to"),
               user=Depends(current_user), db: Session = Depends(get_db), slurm: SlurmAdapter = Depends(get_slurm)):
    """Job accounting as slurmdbd reports it: elapsed time and allocated GPUs per job. For information; billing uses
    the usage ledger (`GET /v1/usage`), which receives the same numbers through the metering system."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    c = _cluster(db, project, cluster_id)
    rows = []
    for r in slurm.accounting(c.external_id, start.timestamp(), end.timestamp()):
        rows.append({"slurm_job_id": r.job_id, "name": r.name, "state": r.state, "start": iso(ts(r.start)),
                     "end": iso(ts(r.end)), "elapsed_seconds": r.elapsed, "gpus": r.gpus, "gpu_seconds": r.elapsed * r.gpus})
    return {"cluster_id": c.id, "jobs": rows, "gpu_seconds": sum(r["gpu_seconds"] for r in rows)}
