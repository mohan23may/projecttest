"""Fine-tuning jobs (SPEC.md sections 6, 7 and 8, phase 3). Part of the `models` service."""
import time

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.evaluation import EvalAdapter, get_eval
from ..adapters.registry import RegistryAdapter, get_registry
from ..adapters.training import TrainingAdapter, get_training
from ..auth import current_user
from ..db import get_db
from ..services import training as svc
from ..services.lifecycle import LifecycleError
from .common import MAX_LIMIT, audit, page

router = APIRouter(prefix="/v1")
SERVICE = "models"
LOG_FOLLOW_SECONDS = 3600


def job_out(j: models.TrainingJob) -> dict:
    iso = lambda t: t.isoformat() if t else None
    return {"id": j.id, "project_id": j.project_id, "status": j.status, "message": j.message, "method": j.method,
            "hyperparams": j.hyperparams, "gpu_type": j.gpu_type, "gpu_count": j.gpu_count, "gpu_seconds": j.gpu_seconds,
            "base_model": j.base_model, "base_model_version_id": j.base_model_version_id, "dataset_id": j.dataset_id,
            "model_id": j.model_id, "model_version_id": j.model_version_id, "output_uri": j.output_uri,
            "created_at": iso(j.created_at), "started_at": iso(j.started_at), "finished_at": iso(j.finished_at),
            "created_by": j.created_by, "progress": _progress(j)}


def _progress(j: models.TrainingJob) -> dict:
    """Live progress and final metrics from the trainer (step, epoch, loss), read through the adapter."""
    if not j.external_id:
        return {}
    try:
        return get_training().status(j.external_id).metrics or {}
    except Exception:                      # progress is a nice-to-have; never fail the request for it
        return {}


def load_job(db: Session, project: models.Project, job_id: str) -> models.TrainingJob:
    j = db.scalar(select(models.TrainingJob).where(models.TrainingJob.id == job_id,
                                                   models.TrainingJob.organisation_id == project.organisation_id,
                                                   models.TrainingJob.project_id == project.id))
    if j is None:
        perm.deny("not_found", "Training job not found", 404)
    return j


@router.get("/training-jobs")
def list_jobs(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
              user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = (select(models.TrainingJob).where(models.TrainingJob.organisation_id == user.organisation_id,
                                          models.TrainingJob.project_id == project.id)
         .order_by(models.TrainingJob.created_at.desc(), models.TrainingJob.id))
    return page(db, q, limit, cursor, job_out)


@router.post("/training-jobs", status_code=201)
def create_job(project_id: str, body: schemas.TrainingJobIn, user=Depends(current_user), db: Session = Depends(get_db),
               training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    try:
        job = svc.submit(db, training, registry, project, user, body)
    except LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    audit(db, user, "training_job.create", job.id, {"after": {"status": job.status, "gpu_count": job.gpu_count,
                                                              "dataset_id": job.dataset_id, "model_id": job.model_id}})
    db.commit()
    return job_out(job)


@router.get("/training-jobs/{job_id}")
def get_job(job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
            training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
            evals: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    job = load_job(db, project, job_id)
    svc.reconcile(db, training, registry, job, evals)   # fresh status without waiting for the next reconciler pass
    return job_out(job)


@router.post("/training-jobs/{job_id}/cancel")
def cancel_job(job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
               training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
               evals: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    job = load_job(db, project, job_id)
    try:
        svc.cancel(db, training, registry, job, evals)
    except LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    audit(db, user, "training_job.cancel", job.id, {"after": {"status": job.status}})
    db.commit()
    return job_out(job)


@router.get("/training-jobs/{job_id}/logs")
def job_logs(job_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
             training: TrainingAdapter = Depends(get_training)):
    """Server-sent events. Follows the log until the job ends, then sends `event: end`."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    external_id = load_job(db, project, job_id).external_id

    def stream():
        sent, deadline = 0, time.monotonic() + LOG_FOLLOW_SECONDS
        while True:
            lines = list(training.logs(external_id))
            for line in lines[sent:]:
                yield f"data: {line}\n\n"
            sent = max(sent, len(lines))
            state = training.status(external_id).state
            if state in svc.TERMINAL or time.monotonic() > deadline:
                yield f"event: end\ndata: {state}\n\n"
                return
            time.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
