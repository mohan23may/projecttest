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
from ...adapters.billing import BillingAdapter, get_billing
from ...adapters.evaluation import EvalAdapter, get_eval
from ...adapters.gateway import GatewayAdapter, get_gateway
from ...adapters.registry import RegistryAdapter, get_registry
from ...adapters.serving import ServingAdapter, get_serving
from ...adapters.storage import StorageAdapter, get_storage
from ...adapters.training import TrainingAdapter, get_training
from ...auth import current_user
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from ...services import evaluation as eval_svc, lifecycle, training as train_svc
from ...services.lifecycle import LifecycleError
from . import finetuning as fts, schemas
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
    was_active = job.status in train_svc.ACTIVE
    train_svc.reconcile(db, training, registry, job, evals)
    spec = fts.spec_row(db, ft)
    if spec is not None and (was_active or job.status in train_svc.ACTIVE or not spec.metrics_synced):
        fts.sync(db, training, ft, job)                   # numeric metrics and checkpoints (docs/FINE-TUNING.md)
        if job.status not in train_svc.ACTIVE:
            spec.metrics_synced = True
        db.commit()
    if job.model_version_id is None:
        return
    version = db.get(models.ModelVersion, job.model_version_id)
    if ft.method in ("full", "qlora") and version.kind != "full":
        version.kind = "full"                             # full and merged QLoRA weights are served on their own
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
    if spec is not None and spec.judge_model and fts.latest_judge(db, ft) is None:
        fts.start_judge(db, evals, ft, version, spec.judge_model, "fine-tune")      # LLM-as-judge against the base
    db.commit()
    if ft.evaluation_id:
        eval_svc.reconcile(db, evals, db.get(models.Evaluation, ft.evaluation_id))
    run = fts.latest_judge(db, ft)
    if run is not None and run.status in ("queued", "running"):
        fts.reconcile_judge(db, evals, run)
        db.commit()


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
    if not ev.gate_passed:
        return "rejected"
    spec = fts.spec_row(db, ft)
    if spec is not None and spec.min_win_rate is not None:     # the judge is part of the gate when a minimum is set
        run = fts.latest_judge(db, ft)
        if run is None or run.status in ("queued", "running"):
            return "evaluating"
        if run.status == "failed":
            return "evaluation_failed"
        if (run.results or {}).get("win_rate", 0) < spec.min_win_rate:
            return "rejected"
    return "ready_to_promote"


def ft_out(db: Session, ft: FineTune) -> dict:
    job = db.get(models.TrainingJob, ft.training_job_id)
    version = db.get(models.ModelVersion, job.model_version_id) if job.model_version_id else None
    spec = fts.spec_row(db, ft)
    point = fts.latest(db, ft)
    total = spec.total_steps if spec else 0
    step = point["step"] if point else 0
    model = db.get(models.Model, job.model_id)
    return {"id": ft.id, "project_id": ft.project_id, "objective": spec.objective if spec else "sft", "method": ft.method,
            "status": status_of(db, ft), "output_model_name": model.name if model else None, "base_model": job.base_model,
            "dataset_id": job.dataset_id,
            "training_job": {"id": job.id, "status": job.status, "gpu_type": job.gpu_type, "gpu_count": job.gpu_count,
                             "gpu_seconds": job.gpu_seconds, "message": job.message,
                             "started_at": iso(job.started_at), "finished_at": iso(job.finished_at)},
            "progress": {"step": step, "total_steps": total, "percent": round(100 * step / total, 1) if total else None,
                         "latest": point},
            "spec": fts.spec_out(spec),
            "cost": fts.cost.actual(get_billing(), ft.organisation_id, job.gpu_type, job.gpu_seconds),
            "model_version": version_out(db, version) if version else None, "eval_suite": ft.eval_suite,
            "evaluation": {"held_out_loss": fts.held_out_loss(db, ft), "judge": fts.judge_out(fts.latest_judge(db, ft)),
                           "min_win_rate": spec.min_win_rate if spec else None},
            "checkpoints": len(fts.checkpoints(db, ft)),
            "endpoint_id": ft.endpoint_id, "created_at": iso(ft.created_at), "created_by": ft.created_by}


@router.post("/fine-tunes", status_code=201)
def create_fine_tune(project_id: str, body: schemas.FineTuneIn, user=Depends(current_user), db: Session = Depends(get_db),
                     training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
                     storage: StorageAdapter = Depends(get_storage), billing: BillingAdapter = Depends(get_billing)):
    """Launches a fine-tune with any supported objective and method (docs/FINE-TUNING.md). The request is checked
    against the method x model support, the dataset's kind, the hyperparameter ranges, the reward spec and the
    sizing; the estimate priced by the billing rate card is kept with it."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    ft = fts.launch(db, training, registry, storage, billing, project, user, body)
    job = db.get(models.TrainingJob, ft.training_job_id)
    audit(db, user, "fine_tune.create", ft.id, {"after": {"training_job_id": job.id, "objective": body.objective,
                                                          "method": body.method, "gpu_count": job.gpu_count,
                                                          "eval_suite": body.eval_suite}})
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
