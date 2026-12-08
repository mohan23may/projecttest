"""Experiment tracking (A2.5), managed fine-tuning (A2.6) and evaluation reports (A2.7). Part of the `models`
service; promotion to an endpoint also needs `create` on `inference`.

Fine-tuning is a thin layer over what exists: `services.training` submits the job and registers the version,
`services.evaluation` evaluates it against its base, and `services.lifecycle` approves and deploys it. This module adds
the full fine-tuning method, starts the evaluation itself, and promotes in one step.
"""
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...adapters.evaluation import EvalAdapter, get_eval
from ...adapters.gateway import GatewayAdapter, get_gateway
from ...adapters.registry import RegistryAdapter, get_registry
from ...adapters.serving import ServingAdapter, get_serving
from ...adapters.training import TrainingAdapter, get_training
from ...auth import current_user
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from ...services import evaluation as eval_svc, lifecycle, training as train_svc
from ...services.lifecycle import LifecycleError
from . import schemas
from .adapters.tracking import TrackingAdapter, TrackingError, get_tracking
from .common import iso, load
from .tables import Experiment, FineTune

router = APIRouter(prefix="/v1/workloads")
SERVICE = "models"


def _raise(e: LifecycleError):
    perm.deny(e.code, e.message, e.status)


# Experiment tracking (A2.5)

def exp_out(e: Experiment) -> dict:
    return {"id": e.id, "project_id": e.project_id, "name": e.name, "mlflow_name": e.mlflow_name,
            "mlflow_experiment_id": e.mlflow_experiment_id, "created_at": iso(e.created_at), "created_by": e.created_by}


def _experiment(db: Session, tracking: TrackingAdapter, project: models.Project, user: models.User, name: str) -> Experiment:
    e = db.scalar(select(Experiment).where(Experiment.organisation_id == project.organisation_id,
                                           Experiment.project_id == project.id, Experiment.name == name))
    if e is None:
        mlflow_name = f"{project.organisation_id}/{project.id}/{name}"
        try:
            eid = tracking.create_experiment(mlflow_name, {"organisation_id": project.organisation_id, "project_id": project.id})
        except TrackingError as err:
            perm.deny("tracking_unavailable", str(err), 502)
        e = Experiment(organisation_id=project.organisation_id, project_id=project.id, name=name, mlflow_name=mlflow_name,
                       mlflow_experiment_id=eid, created_by=user.email)
        db.add(e)
        db.flush()
        audit(db, user, "experiment.create", e.id, {"after": {"name": name}})
    return e


@router.get("/experiments")
def list_experiments(project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                     tracking: TrackingAdapter = Depends(get_tracking)):
    """The project's experiments. A `default` experiment is created on first use."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    if db.scalar(select(Experiment.id).where(Experiment.organisation_id == project.organisation_id,
                                             Experiment.project_id == project.id).limit(1)) is None:
        _experiment(db, tracking, project, user, "default")
        db.commit()
    rows = db.scalars(select(Experiment).where(Experiment.organisation_id == user.organisation_id,
                                               Experiment.project_id == project.id).order_by(Experiment.name))
    return {"items": [exp_out(e) for e in rows]}


@router.post("/experiments", status_code=201)
def create_experiment(project_id: str, body: schemas.ExperimentIn, user=Depends(current_user), db: Session = Depends(get_db),
                      tracking: TrackingAdapter = Depends(get_tracking)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    if db.scalar(select(Experiment.id).where(Experiment.organisation_id == project.organisation_id,
                                             Experiment.project_id == project.id, Experiment.name == body.name)):
        perm.deny("already_exists", "An experiment with this name exists in the project", 409)
    e = _experiment(db, tracking, project, user, body.name)
    db.commit()
    return exp_out(e)


@router.get("/experiments/{experiment_id}/runs")
def list_runs(experiment_id: str, project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
              user=Depends(current_user), db: Session = Depends(get_db), tracking: TrackingAdapter = Depends(get_tracking)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    e = load(db, Experiment, experiment_id, project, "Experiment")
    return {"items": tracking.search_runs([e.mlflow_experiment_id], limit)}   # only this tenant's experiment id


@router.post("/experiments/{experiment_id}/runs", status_code=201)
def log_run(experiment_id: str, project_id: str, body: schemas.RunIn, user=Depends(current_user), db: Session = Depends(get_db),
            tracking: TrackingAdapter = Depends(get_tracking)):
    """Records a finished run (parameters and metrics only). Training code normally logs to MLflow itself."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    e = load(db, Experiment, experiment_id, project, "Experiment")
    run_id = tracking.log_run(e.mlflow_experiment_id, body.run_name, body.params, body.metrics,
                              {"console.user": user.email, "console.project_id": project.id})
    audit(db, user, "experiment.run", e.id, {"run_id": run_id})
    db.commit()
    return {"run_id": run_id, "experiment_id": e.id}


# Registered versions with lineage and evaluation report (A2.5, A2.7)

def _report(ev: models.Evaluation | None) -> dict | None:
    if ev is None:
        return None
    return {"evaluation_id": ev.id, "status": ev.status, "suite": ev.suite, "baseline_version_id": ev.baseline_version_id,
            "gate_passed": ev.gate_passed, "results": ev.results, "finished_at": iso(ev.finished_at)}


def _latest_eval(db: Session, version: models.ModelVersion) -> models.Evaluation | None:
    return db.scalar(select(models.Evaluation).where(
        models.Evaluation.organisation_id == version.organisation_id, models.Evaluation.model_version_id == version.id)
        .order_by(models.Evaluation.created_at.desc()).limit(1))


def version_out(db: Session, v: models.ModelVersion) -> dict:
    model = db.get(models.Model, v.model_id)
    base = None
    if v.job_id:
        job = db.get(models.TrainingJob, v.job_id)
        bv = db.get(models.ModelVersion, job.base_model_version_id) if job else None
        bm = db.get(models.Model, bv.model_id) if bv else None
        if bv and bm:
            base = {"model_id": bm.id, "model_name": bm.name, "version_id": bv.id, "version": bv.version,
                    "source": bm.source}
    return {"id": v.id, "model_id": model.id, "model_name": model.name, "version": v.version, "kind": v.kind,
            "stage": v.stage, "registry": {"name": model.mlflow_name, "version": v.registry_version},
            "base": base, "training_job_id": v.job_id, "dataset_id": v.dataset_id,
            "evaluation": _report(_latest_eval(db, v)), "created_at": iso(v.created_at)}


@router.get("/registry/versions")
def registry_versions(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                      user=Depends(current_user), db: Session = Depends(get_db)):
    """The project's registered versions, each linked to the catalogue model it came from and to its evaluation."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = (select(models.ModelVersion).where(models.ModelVersion.organisation_id == user.organisation_id,
                                           models.ModelVersion.project_id == project.id)
         .order_by(models.ModelVersion.created_at.desc(), models.ModelVersion.id))
    return page(db, q, limit, cursor, lambda v: version_out(db, v))


# Managed fine-tuning (A2.6, A2.7)

def advance(db: Session, ft: FineTune, training: TrainingAdapter, registry: RegistryAdapter, evals: EvalAdapter) -> None:
    """Brings a fine-tune forward: training status, version registration, then its evaluation."""
    job = db.get(models.TrainingJob, ft.training_job_id)
    train_svc.reconcile(db, training, registry, job, evals)
    if job.model_version_id is None:
        return
    version = db.get(models.ModelVersion, job.model_version_id)
    if ft.method == "full" and version.kind != "full":
        # services.training registers every version as a LoRA adapter (phase 3 only offered LoRA). A full fine-tune
        # produces whole weights, so the version is corrected before it is evaluated or served.
        version.kind = "full"
    if ft.evaluation_id is None:
        existing = _latest_eval(db, version)       # the project's default evaluation may have started already
        if existing is not None:
            ft.evaluation_id = existing.id
        elif version.stage == "candidate":
            project = db.get(models.Project, ft.project_id)
            try:
                ev = eval_svc.submit(db, evals, project, "fine-tune", version, None, ft.eval_suite, ft.max_regression)
                ft.evaluation_id = ev.id
            except LifecycleError as e:
                db.add(models.AuditLog(organisation_id=ft.organisation_id, actor="fine-tune", action="evaluation.not_started",
                                       target=version.id, detail={"reason": e.code}))
    db.commit()
    if ft.evaluation_id:
        eval_svc.reconcile(db, evals, db.get(models.Evaluation, ft.evaluation_id))


def status_of(db: Session, ft: FineTune) -> str:
    job = db.get(models.TrainingJob, ft.training_job_id)
    if ft.endpoint_id:
        return "promoted"
    if job.status in ("queued", "running"):
        return "training"
    if job.status in ("failed", "cancelled"):
        return f"training_{job.status}"
    if job.model_version_id is None:
        return "registering"
    ev = db.get(models.Evaluation, ft.evaluation_id) if ft.evaluation_id else None
    if ev is None:
        return "registered"
    if ev.status in ("queued", "running"):
        return "evaluating"
    if ev.status == "failed":
        return "evaluation_failed"
    return "ready_to_promote" if ev.gate_passed else "rejected"


def ft_out(db: Session, ft: FineTune) -> dict:
    job = db.get(models.TrainingJob, ft.training_job_id)
    version = db.get(models.ModelVersion, job.model_version_id) if job.model_version_id else None
    return {"id": ft.id, "project_id": ft.project_id, "method": ft.method, "status": status_of(db, ft),
            "training_job": {"id": job.id, "status": job.status, "gpu_type": job.gpu_type, "gpu_count": job.gpu_count,
                             "gpu_seconds": job.gpu_seconds, "message": job.message},
            "model_version": version_out(db, version) if version else None, "eval_suite": ft.eval_suite,
            "endpoint_id": ft.endpoint_id, "created_at": iso(ft.created_at), "created_by": ft.created_by}


@router.post("/fine-tunes", status_code=201)
def create_fine_tune(project_id: str, body: schemas.FineTuneIn, user=Depends(current_user), db: Session = Depends(get_db),
                     training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    try:
        job = train_svc.submit(db, training, registry, project, user, body)   # body carries method lora or full
    except LifecycleError as e:
        _raise(e)
    ft = FineTune(organisation_id=project.organisation_id, project_id=project.id, training_job_id=job.id, method=body.method,
                  eval_suite=body.eval_suite, max_regression=body.max_regression, created_by=user.email)
    db.add(ft)
    db.flush()
    audit(db, user, "fine_tune.create", ft.id, {"after": {"training_job_id": job.id, "method": body.method,
                                                          "gpu_count": body.gpu_count, "eval_suite": body.eval_suite}})
    db.commit()
    return ft_out(db, ft)


@router.get("/fine-tunes")
def list_fine_tunes(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                    user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = (select(FineTune).where(FineTune.organisation_id == user.organisation_id, FineTune.project_id == project.id)
         .order_by(FineTune.created_at.desc(), FineTune.id))
    return page(db, q, limit, cursor, lambda f: ft_out(db, f))


@router.get("/fine-tunes/{fine_tune_id}")
def get_fine_tune(fine_tune_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                  training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
                  evals: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    ft = load(db, FineTune, fine_tune_id, project, "Fine-tune")
    advance(db, ft, training, registry, evals)
    return ft_out(db, ft)


@router.post("/fine-tunes/{fine_tune_id}/promote")
def promote(fine_tune_id: str, project_id: str, body: schemas.PromoteIn, user=Depends(current_user),
            db: Session = Depends(get_db), training: TrainingAdapter = Depends(get_training),
            registry: RegistryAdapter = Depends(get_registry), evals: EvalAdapter = Depends(get_eval),
            serving: ServingAdapter = Depends(get_serving), gateway: GatewayAdapter = Depends(get_gateway)):
    """One step from an evaluated version to serving: approve it (the evaluation gate must have passed), then deploy
    it with `replace` to an existing dedicated endpoint or to a new one."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    perm.require(db, user, project_id, "create", "inference")
    if (body.endpoint_id is None) == (body.new_endpoint is None):
        perm.deny("invalid_request", "Give endpoint_id or new_endpoint", 422)
    ft = load(db, FineTune, fine_tune_id, project, "Fine-tune")
    advance(db, ft, training, registry, evals)
    state = status_of(db, ft)
    if state != "ready_to_promote":
        perm.deny("not_promotable", f"The fine-tune is {state}; it must be evaluated and pass the gate first", 409)
    job = db.get(models.TrainingJob, ft.training_job_id)
    version = db.get(models.ModelVersion, job.model_version_id)
    settings = lifecycle.settings_for(db, project)
    try:
        if version.stage == "candidate":
            lifecycle.approve(db, version, settings)
            audit(db, user, "model_version.stage", version.id, {"before": "candidate", "after": "approved",
                                                                "fine_tune_id": ft.id})
        if body.endpoint_id:
            endpoint = db.scalar(select(models.Endpoint).where(
                models.Endpoint.id == body.endpoint_id, models.Endpoint.organisation_id == project.organisation_id,
                models.Endpoint.project_id == project.id, models.Endpoint.status != "deleted"))
            if endpoint is None:
                perm.deny("not_found", "Endpoint not found", 404)
        else:
            ne = body.new_endpoint
            if db.scalar(select(models.Endpoint.id).where(
                    models.Endpoint.organisation_id == project.organisation_id, models.Endpoint.project_id == project.id,
                    models.Endpoint.name == ne.name, models.Endpoint.status != "deleted")):
                perm.deny("already_exists", "An endpoint with this name exists in the project", 409)
            endpoint = lifecycle.create_endpoint(db, serving, project, user, SimpleNamespace(
                name=ne.name, type="dedicated", gpu_type=ne.gpu_type, gpus_per_replica=ne.gpus_per_replica,
                min_replicas=ne.min_replicas, max_replicas=ne.max_replicas, engine="vllm", routing=None))
            audit(db, user, "endpoint.create", endpoint.id, {"after": {"name": endpoint.name, "type": endpoint.type,
                                                                       "routing": endpoint.routing}})
        lifecycle.deploy(db, serving, gateway, endpoint, version, db.get(models.Model, version.model_id), settings,
                         "replace", None, user.email)
    except LifecycleError as e:
        _raise(e)
    ft.endpoint_id = endpoint.id
    audit(db, user, "fine_tune.promote", ft.id, {"model_version_id": version.id, "endpoint_id": endpoint.id})
    db.commit()
    return {**ft_out(db, ft), "endpoint": {"id": endpoint.id, "name": endpoint.name, "status": endpoint.status,
                                           "url": endpoint.url, "model": endpoint.model_name}}
