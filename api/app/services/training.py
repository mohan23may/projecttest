"""Fine-tuning: job submission and SPEC.md section 8, event 1 (a training job succeeds)."""
import threading
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import config, models
from ..adapters.evaluation import EvalAdapter
from ..adapters.registry import RegistryAdapter, RegistryError
from ..adapters.training import TrainingAdapter, TrainingJobSpec
from . import evaluation, lifecycle, registry as reg
from .lifecycle import LifecycleError

ACTIVE = ("queued", "running")
TERMINAL = ("succeeded", "failed", "cancelled")
_lock = threading.Lock()  # one reconciliation at a time in this process; the unique job_id guards across processes


def _ts(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, timezone.utc) if value else None


def _audit(db, organisation_id, actor, action, target, detail=None):
    db.add(models.AuditLog(organisation_id=organisation_id, actor=actor, action=action, target=target, detail=detail))


def base_of(model: models.Model, version: models.ModelVersion) -> str:
    """What the trainer loads as the base: the Hugging Face id for a catalogue model, otherwise the artifact."""
    return model.base_model if model.source == "catalogue" and model.base_model else version.artifact_uri


def submit(db: Session, training: TrainingAdapter, registry: RegistryAdapter, project: models.Project, user: models.User,
           body, hyperparams: dict | None = None, prepare=None) -> models.TrainingJob:
    """`hyperparams` replaces body.hyperparams (already validated by app/finetuning/hyperparams.py); `prepare(job)`
    returns extra TrainingJobSpec fields (objective, reward, ...) once the job has its id."""
    if not lifecycle.has_cluster(db, project):
        raise LifecycleError(409, "no_cluster", "Fine-tuning needs a cluster attached to the project (SPEC.md 15.2)")
    dataset = db.scalar(select(models.Dataset).where(models.Dataset.id == body.dataset_id,
                                                     models.Dataset.organisation_id == project.organisation_id,
                                                     models.Dataset.project_id == project.id))
    if dataset is None:
        raise LifecycleError(404, "not_found", "Dataset not found")
    if dataset.status != "ready":
        raise LifecycleError(409, "dataset_not_ready", f"Dataset is {dataset.status}")
    base_version = reg.get_version(db, project, body.base_model_version_id)
    if base_version is None:
        raise LifecycleError(404, "not_found", "Base model version not found")
    if base_version.kind != "full":
        raise LifecycleError(422, "invalid_request", "Fine-tune from a full model, not from a LoRA adapter")
    base_model_row = db.get(models.Model, base_version.model_id)
    base = base_of(base_model_row, base_version)
    if lifecycle.gpus_in_use(db, project) + body.gpu_count > project.gpu_quota:
        raise LifecycleError(403, "quota_exceeded", "The job needs more GPUs than the project has left")

    output = db.scalar(select(models.Model).where(models.Model.organisation_id == project.organisation_id,
                                                  models.Model.project_id == project.id, models.Model.name == body.output_model_name))
    if output is None:
        output = reg.create_model(db, registry, project, user, name=body.output_model_name, source="fine_tuned",
                                  base_model=base, description=f"Fine-tuned from {base_model_row.name} v{base_version.version}")
    elif output.source != "fine_tuned" or output.base_model != base:
        raise LifecycleError(409, "already_exists", "A different model already has this name in the project")

    job = models.TrainingJob(organisation_id=project.organisation_id, project_id=project.id, model_id=output.id,
                             dataset_id=dataset.id, base_model=base, base_model_version_id=base_version.id, method=body.method,
                             hyperparams=hyperparams if hyperparams is not None else body.hyperparams.model_dump(),
                             gpu_type=body.gpu_type, gpu_count=body.gpu_count,
                             output_uri="", created_by=user.email)
    db.add(job)
    db.flush()
    job.output_uri = f"s3://{config.ARTIFACT_BUCKET}/{project.organisation_id}/{project.id}/jobs/{job.id}/adapter"
    extra = prepare(job) if prepare else {}
    spec = TrainingJobSpec(project.organisation_id, project.id, job.id, base, dataset.uri, job.method, job.hyperparams,
                           job.gpu_type, job.gpu_count, job.output_uri, **extra)
    job.external_id = training.submit(spec)
    return job


def reconcile(db: Session, training: TrainingAdapter, registry: RegistryAdapter, job: models.TrainingJob,
              evals: EvalAdapter | None = None) -> None:
    """Brings one job up to date with the adapter. On success, registers exactly one candidate version."""
    with _lock:
        db.refresh(job)
        if job.status in TERMINAL and not (job.status == "succeeded" and job.model_version_id is None):
            return
        st = training.status(job.external_id)
        before = job.status
        job.status, job.gpu_seconds, job.message = st.state, st.gpu_seconds, st.message
        job.started_at = job.started_at or _ts(st.started_at)
        job.finished_at = job.finished_at or _ts(st.finished_at)
        if before != job.status:
            _audit(db, job.organisation_id, "reconciler", "training_job.status", job.id, {"before": before, "after": job.status})
        if job.status == "succeeded" and job.model_version_id is None:
            _register(db, registry, job, st.artifact_uri or job.output_uri, evals)
        db.commit()


def _register(db: Session, registry: RegistryAdapter, job: models.TrainingJob, artifact_uri: str,
              evals: EvalAdapter | None) -> None:
    existing = db.scalar(select(models.ModelVersion).where(models.ModelVersion.job_id == job.id))
    if existing is not None:
        job.model_version_id = existing.id
        return
    model = db.get(models.Model, job.model_id)
    try:
        with db.begin_nested():
            kind = "lora" if job.method == "lora" else "full"     # QLoRA results are merged into the base for serving
            version = reg.register_version(db, registry, model, "reconciler", artifact_uri=artifact_uri, kind=kind,
                                           dataset_id=job.dataset_id, job_id=job.id)
    except RegistryError as e:
        job.message = f"Training succeeded; registering the version failed and will be retried: {e}"
        return
    except IntegrityError:   # another process registered it first
        job.model_version_id = db.scalar(select(models.ModelVersion.id).where(models.ModelVersion.job_id == job.id))
        return
    job.model_version_id = version.id
    job.message = None
    _audit(db, job.organisation_id, "reconciler", "model_version.register", version.id,
           {"model_id": model.id, "version": version.version, "stage": "candidate", "job_id": job.id, "dataset_id": job.dataset_id})
    if evals is not None:
        evaluation.start_default(db, evals, version)


def reconcile_all(db: Session, training: TrainingAdapter, registry: RegistryAdapter, evals: EvalAdapter | None = None) -> int:
    pending = list(db.scalars(select(models.TrainingJob).where(
        (models.TrainingJob.status.in_(ACTIVE)) |
        ((models.TrainingJob.status == "succeeded") & (models.TrainingJob.model_version_id.is_(None))))))
    for job in pending:
        reconcile(db, training, registry, job, evals)
    return len(pending)


def cancel(db: Session, training: TrainingAdapter, registry: RegistryAdapter, job: models.TrainingJob,
           evals: EvalAdapter | None = None) -> None:
    reconcile(db, training, registry, job, evals)
    if job.status not in ACTIVE:
        raise LifecycleError(409, "not_cancellable", f"Job is {job.status}")
    training.cancel(job.external_id)
    reconcile(db, training, registry, job, evals)
