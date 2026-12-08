"""Training templates (A2.2) and batch queues (A2.4). Part of the `jobs` service.

A job is rendered from a template into a TrainJob or RayJob manifest, labelled for the project's Kueue LocalQueue and
priority class, and applied through the JobAdapter. Kueue (the mock plays it) admits it when it fits in the
project's GPU quota, highest priority first.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...auth import current_user
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from . import kueue, schemas, templates as tpl
from .adapters.kube import JobAdapter, get_jobs
from .common import attached_kubernetes, iso, load, ts
from .tables import QueueSettings, WorkloadJob

router = APIRouter(prefix="/v1/workloads")
SERVICE = "jobs"
ACTIVE = ("queued", "running")


def job_out(j: WorkloadJob) -> dict:
    return {"id": j.id, "project_id": j.project_id, "name": j.name, "template": j.template, "kind": j.kind,
            "params": j.params, "priority_class": j.priority_class, "gpu_type": j.gpu_type, "gpus": j.gpus,
            "status": j.status, "message": j.message, "admitted_at": iso(j.admitted_at), "finished_at": iso(j.finished_at),
            "created_at": iso(j.created_at), "created_by": j.created_by}


def queue_out(s: QueueSettings, in_use: int) -> dict:
    return {"cluster_queue": kueue.cluster_queue_name(s.project_id), "local_queue": kueue.LOCAL_QUEUE,
            "namespace": s.namespace, "gpu_type": s.gpu_type, "gpu_quota": s.gpu_quota, "gpus_admitted": in_use,
            "borrowing": False, "queueing_strategy": "BestEffortFIFO", "priority_classes": kueue.PRIORITY_CLASSES,
            "applied_at": iso(s.applied_at)}


def settings(db: Session, project: models.Project) -> tuple[QueueSettings, models.Cluster]:
    cluster, namespace = attached_kubernetes(db, project)
    s = db.get(QueueSettings, project.id)
    if s is None:
        s = QueueSettings(project_id=project.id, organisation_id=project.organisation_id, namespace=namespace,
                          gpu_type=cluster.gpu_type, gpu_quota=project.gpu_quota)
        db.add(s)
        db.flush()
    return s, cluster


def manifests(s: QueueSettings) -> list[dict]:
    return kueue.render(s.project_id, s.namespace, s.gpu_type, s.gpu_quota)


def ensure_applied(db: Session, jobs: JobAdapter, project: models.Project) -> tuple[QueueSettings, models.Cluster]:
    s, cluster = settings(db, project)
    if s.applied_at is None:
        for m in manifests(s):
            jobs.apply(cluster.id, m)
        s.applied_at = datetime.now(timezone.utc)
    return s, cluster


def refresh(jobs: JobAdapter, cluster_id: str, j: WorkloadJob) -> None:
    if j.status not in ACTIVE or not j.external_id:
        return
    st = jobs.status(cluster_id, j.external_id)
    j.status, j.message = st.state, st.message
    j.admitted_at = j.admitted_at or ts(st.admitted_at)
    j.finished_at = j.finished_at or ts(st.finished_at)


def _refresh_project(db: Session, jobs: JobAdapter, project: models.Project, cluster_id: str) -> None:
    for j in db.scalars(select(WorkloadJob).where(WorkloadJob.organisation_id == project.organisation_id,
                                                  WorkloadJob.project_id == project.id, WorkloadJob.status.in_(ACTIVE))):
        refresh(jobs, cluster_id, j)


def _in_use(db: Session, project: models.Project) -> int:
    rows = db.scalars(select(WorkloadJob).where(WorkloadJob.organisation_id == project.organisation_id,
                                                WorkloadJob.project_id == project.id, WorkloadJob.status == "running"))
    return sum(j.gpus for j in rows)


# Templates (A2.2)

@router.get("/templates")
def list_templates(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require(db, user, project_id, "read", SERVICE)
    return {"items": tpl.CATALOGUE}


@router.post("/templates/{key}/render")
def render_template(key: str, project_id: str, body: schemas.RenderIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """The manifest a job from this template would apply, as YAML. Nothing is created."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    s, _ = settings(db, project)
    try:
        p = tpl.params_for(key, body.params.model_dump(), job_id="preview", name=body.name, namespace=s.namespace,
                           queue=kueue.LOCAL_QUEUE, priority_class=body.priority_class, gpu_type=s.gpu_type)
        manifest = tpl.render(key, p)
    except tpl.TemplateError as e:
        perm.deny("invalid_request", str(e), 404 if key not in tpl.BY_KEY else 422)
    db.rollback()                         # previews create no settings row
    return {"template": key, "kind": manifest["kind"], "gpus": tpl.gpus_of(manifest), "manifest": manifest,
            "yaml": tpl.to_yaml([manifest])}


# Queue (A2.4)

@router.get("/queue")
def get_queue(project_id: str, user=Depends(current_user), db: Session = Depends(get_db), jobs: JobAdapter = Depends(get_jobs)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    s, cluster = settings(db, project)
    _refresh_project(db, jobs, project, cluster.id)
    db.commit()
    return queue_out(s, _in_use(db, project))


@router.get("/queue/manifests", response_class=PlainTextResponse)
def queue_manifests(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Kueue manifests (kueue.x-k8s.io/v1beta1) for this project, as multi-document YAML."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    s, _ = settings(db, project)
    db.commit()
    return PlainTextResponse(tpl.to_yaml(manifests(s)), media_type="application/yaml")


@router.put("/queue")
def set_queue(project_id: str, body: schemas.QueueIn, user=Depends(current_user), db: Session = Depends(get_db),
              jobs: JobAdapter = Depends(get_jobs)):
    project = perm.require(db, user, project_id, "manage", SERVICE)
    if body.gpu_quota > project.gpu_quota:
        perm.deny("quota_exceeded", f"The queue cannot have more GPUs than the project quota ({project.gpu_quota})")
    s, cluster = settings(db, project)
    before = s.gpu_quota
    s.gpu_quota = body.gpu_quota
    for m in manifests(s):
        jobs.apply(cluster.id, m)
    s.applied_at = datetime.now(timezone.utc)
    audit(db, user, "queue.update", project.id, {"before": {"gpu_quota": before}, "after": {"gpu_quota": s.gpu_quota}})
    db.commit()
    return queue_out(s, _in_use(db, project))


# Jobs (A2.2 run through A2.4)

@router.post("/jobs", status_code=201)
def submit_job(project_id: str, body: schemas.WorkloadJobIn, user=Depends(current_user), db: Session = Depends(get_db),
               jobs: JobAdapter = Depends(get_jobs)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    if body.template not in tpl.BY_KEY:
        perm.deny("not_found", "Template not found", 404)
    s, cluster = ensure_applied(db, jobs, project)
    j = WorkloadJob(organisation_id=project.organisation_id, project_id=project.id, name=body.name, template=body.template,
                    params={k: v for k, v in body.params.model_dump().items() if v is not None},
                    kind=tpl.BY_KEY[body.template]["kind"], priority_class=body.priority_class, gpu_type=s.gpu_type,
                    gpus=0, created_by=user.email)
    db.add(j)
    db.flush()
    try:
        p = tpl.params_for(body.template, j.params, job_id=j.id, name=f"{body.name}-{j.id[:6]}", namespace=s.namespace,
                           queue=kueue.LOCAL_QUEUE, priority_class=body.priority_class, gpu_type=s.gpu_type)
        manifest = tpl.render(body.template, p)
    except tpl.TemplateError as e:
        perm.deny("invalid_request", str(e), 422)
    j.gpus = tpl.gpus_of(manifest)
    if j.gpus > s.gpu_quota:
        perm.deny("exceeds_queue_quota", f"The job needs {j.gpus} GPUs; the project's queue has {s.gpu_quota}, so it "
                  "could never be admitted", 422)
    j.external_id = jobs.apply(cluster.id, manifest)
    refresh(jobs, cluster.id, j)
    audit(db, user, "workload_job.create", j.id, {"after": {"template": j.template, "gpus": j.gpus,
                                                            "priority_class": j.priority_class, "status": j.status}})
    db.commit()
    return job_out(j)


@router.get("/jobs")
def list_jobs(project_id: str, status: str | None = None, limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
              cursor: str | None = None, user=Depends(current_user), db: Session = Depends(get_db),
              jobs: JobAdapter = Depends(get_jobs)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = select(WorkloadJob).where(WorkloadJob.organisation_id == user.organisation_id, WorkloadJob.project_id == project.id)
    if db.scalar(q.where(WorkloadJob.status.in_(ACTIVE)).limit(1)) is not None:
        _, cluster = settings(db, project)
        _refresh_project(db, jobs, project, cluster.id)
        db.commit()
    if status:
        q = q.where(WorkloadJob.status == status)
    return page(db, q.order_by(WorkloadJob.created_at.desc(), WorkloadJob.id), limit, cursor, job_out)


@router.get("/jobs/{job_id}")
def get_job(job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
            jobs: JobAdapter = Depends(get_jobs)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    j = load(db, WorkloadJob, job_id, project, "Job")
    if j.status in ACTIVE:
        _, cluster = settings(db, project)
        refresh(jobs, cluster.id, j)
        db.commit()
    return job_out(j)


@router.get("/jobs/{job_id}/manifest", response_class=PlainTextResponse)
def job_manifest(job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    j = load(db, WorkloadJob, job_id, project, "Job")
    s, _ = settings(db, project)
    p = tpl.params_for(j.template, j.params, job_id=j.id, name=f"{j.name}-{j.id[:6]}", namespace=s.namespace,
                       queue=kueue.LOCAL_QUEUE, priority_class=j.priority_class, gpu_type=j.gpu_type)
    db.commit()
    return PlainTextResponse(tpl.to_yaml([tpl.render(j.template, p)]), media_type="application/yaml")


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
               jobs: JobAdapter = Depends(get_jobs)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    j = load(db, WorkloadJob, job_id, project, "Job")
    _, cluster = settings(db, project)
    refresh(jobs, cluster.id, j)
    if j.status not in ACTIVE:
        perm.deny("not_cancellable", f"Job is {j.status}", 409)
    jobs.delete(cluster.id, j.external_id)
    refresh(jobs, cluster.id, j)
    audit(db, user, "workload_job.cancel", j.id, {"after": {"status": j.status}})
    db.commit()
    return job_out(j)
