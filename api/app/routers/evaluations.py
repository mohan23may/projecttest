"""Evaluations against a baseline (SPEC.md sections 6, 8 and 9, phase 4). Part of the `models` service."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.evaluation import EvalAdapter, get_eval
from ..auth import current_user
from ..db import get_db
from ..services import evaluation as svc, registry as reg
from ..services.lifecycle import LifecycleError
from .common import MAX_LIMIT, page

router = APIRouter(prefix="/v1")
SERVICE = "models"


def evaluation_out(e: models.Evaluation) -> dict:
    iso = lambda t: t.isoformat() if t else None
    return {"id": e.id, "project_id": e.project_id, "model_version_id": e.model_version_id,
            "baseline_version_id": e.baseline_version_id, "suite": e.suite, "tasks": e.tasks, "status": e.status,
            "message": e.message, "results": e.results, "gate_passed": e.gate_passed, "max_regression": e.max_regression,
            "created_at": iso(e.created_at), "started_at": iso(e.started_at), "finished_at": iso(e.finished_at),
            "created_by": e.created_by}


@router.post("/evaluations", status_code=201)
def create_evaluation(project_id: str, body: schemas.EvaluationIn, user=Depends(current_user), db: Session = Depends(get_db),
                      adapter: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    version = reg.get_version(db, project, body.model_version_id)
    if version is None:
        perm.deny("not_found", "Model version not found", 404)
    baseline = None
    if body.baseline_version_id:
        baseline = reg.get_version(db, project, body.baseline_version_id)
        if baseline is None:
            perm.deny("not_found", "Baseline version not found", 404)
    try:
        ev = svc.submit(db, adapter, project, user.email, version, baseline, body.suite, body.max_regression)
    except LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    db.commit()
    return evaluation_out(ev)


@router.get("/evaluations")
def list_evaluations(project_id: str, model_version_id: str | None = None, limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
                     cursor: str | None = None, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = select(models.Evaluation).where(models.Evaluation.organisation_id == user.organisation_id,
                                        models.Evaluation.project_id == project.id)
    if model_version_id:
        q = q.where(models.Evaluation.model_version_id == model_version_id)
    return page(db, q.order_by(models.Evaluation.created_at.desc(), models.Evaluation.id), limit, cursor, evaluation_out)


@router.get("/evaluations/{evaluation_id}")
def get_evaluation(evaluation_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                   adapter: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    ev = db.scalar(select(models.Evaluation).where(models.Evaluation.id == evaluation_id,
                                                   models.Evaluation.organisation_id == user.organisation_id,
                                                   models.Evaluation.project_id == project.id))
    if ev is None:
        perm.deny("not_found", "Evaluation not found", 404)
    svc.reconcile(db, adapter, ev)
    return evaluation_out(ev)
