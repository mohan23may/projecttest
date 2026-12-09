"""Fine-tuning methods, estimates, monitoring, checkpoints, LLM-as-judge and weights import (docs/FINE-TUNING.md).
Part of the `models` service like the rest of fine-tuning; deploying a checkpoint also needs `create` on `inference`.
"""
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models, permissions as perm
from ...adapters.billing import BillingAdapter, get_billing
from ...adapters.evaluation import EvalAdapter, get_eval
from ...adapters.gateway import GatewayAdapter, get_gateway
from ...adapters.registry import RegistryAdapter, get_registry
from ...adapters.serving import ServingAdapter, get_serving
from ...adapters.storage import StorageAdapter, get_storage
from ...adapters.training import TrainingAdapter, get_training
from ...adapters.weights import HubAdapter, SourceError, get_hub
from ...auth import current_user
from ...db import get_db
from ...finetuning import hyperparams as hpm, methods, trainer, weights as wts
from ...routers.common import MAX_LIMIT, audit, page
from ...routers.datasets import project_prefix
from ...services import evaluation as eval_svc, lifecycle, registry as reg, training as train_svc
from ...services.datasets import KINDS
from ...services.lifecycle import LifecycleError
from ..inference.tables import ModelProvenance
from . import finetuning as fts, schemas
from .common import load
from .models_routes import advance, ft_out, status_of
from .tables import FineTune, TrainingCheckpoint, WeightsImport

router = APIRouter(prefix="/v1/workloads")
SERVICE = "models"


@router.get("/fine-tuning/methods")
def list_methods(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Objectives and methods, what each is for, which base models support each combination, the dataset kinds, and
    the serverless models that can be a teacher or a judge."""
    perm.require(db, user, project_id, "read", SERVICE)
    return {**methods.catalogue(), "dataset_kinds": list(KINDS), "presets": list(hpm.PRESETS),
            "judge_models": sorted(fts.chat_models()), "teacher_models": sorted(fts.chat_models()),
            "default_judge": fts.DEFAULT_JUDGE, "gpu_types": list(fts.sizing.GPU_MEMORY_GB)}


@router.get("/fine-tuning/hyperparameters")
def hyperparameters(project_id: str, base_model_version_id: str, objective: str = Query(pattern="^(sft|dpo|rft|distillation|pretrain|vision_sft)$"),
                    method: str = Query(pattern="^(lora|qlora|full)$"), user=Depends(current_user), db: Session = Depends(get_db)):
    """The fields this objective and method use, their ranges, and each preset's values for this base model."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    _, model, spec = fts.base_of(db, project, base_model_version_id)
    return {"base_model": model.name, "objective": objective, "method": method,
            "supported": methods.support(spec, objective, method) is None, "reason": methods.support(spec, objective, method),
            "support": methods.matrix(spec), "fields": hpm.fields_for(objective, method),
            "presets": {p: hpm.defaults(objective, method, spec, p) for p in hpm.PRESETS}}


@router.post("/fine-tunes/estimate")
def estimate(project_id: str, body: schemas.EstimateIn, user=Depends(current_user), db: Session = Depends(get_db),
             billing: BillingAdapter = Depends(get_billing)):
    """Sizing (GPUs, nodes, memory), steps, training tokens and the cost before launch, priced by the billing rate card."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    return fts.plan_out(fts.plan(db, billing, project, body), body)


def _ft(db: Session, project: models.Project, fine_tune_id: str) -> FineTune:
    return load(db, FineTune, fine_tune_id, project, "Fine-tune")


@router.get("/fine-tunes/{fine_tune_id}/metrics")
def metrics(fine_tune_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
            training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
            evals: EvalAdapter = Depends(get_eval)):
    """Training metrics per logged step as numeric series: {key: [[step, value], ...]}."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    advance(db, ft, training, registry, evals)
    spec = fts.spec_row(db, ft)
    s = fts.series(db, ft)
    return {"fine_tune_id": ft.id, "objective": spec.objective if spec else "sft", "total_steps": spec.total_steps if spec else 0,
            "keys": sorted(s), "series": s}


@router.get("/fine-tunes/{fine_tune_id}/measures")
def measures(fine_tune_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
             training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
             evals: EvalAdapter = Depends(get_eval), billing: BillingAdapter = Depends(get_billing)):
    """Training measures (docs/MEASUREMENTS.md): tokens per second in all and per GPU, step time, model FLOPs
    utilisation against the GPU's dense BF16 peak, goodput with the time lost to queueing, start-up, checkpoint saves
    and restarts, DCGM utilisation and memory, ETA, cost so far and per million training tokens, and rule-based
    insights, each with the measured value that triggered it."""
    from ...adapters.telemetry import get_telemetry
    project = perm.require(db, user, project_id, "read", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    advance(db, ft, training, registry, evals)
    return fts.measures(db, training, billing, get_telemetry(), ft)


@router.get("/fine-tuning/compare")
def compare(project_id: str, limit: int = Query(default=20, ge=1, le=50), user=Depends(current_user), db: Session = Depends(get_db),
            training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
            evals: EvalAdapter = Depends(get_eval), billing: BillingAdapter = Depends(get_billing)):
    """The project's fine-tunes side by side on the same measures (the experiment view): throughput per GPU, MFU,
    goodput, cost so far and per million training tokens, held-out loss and the judge's win rate. Newest first."""
    from ...adapters.telemetry import get_telemetry
    project = perm.require(db, user, project_id, "read", SERVICE)
    rows = list(db.scalars(select(FineTune).where(FineTune.organisation_id == user.organisation_id, FineTune.project_id == project.id)
                           .order_by(FineTune.created_at.desc(), FineTune.id).limit(limit)))
    tel = get_telemetry()
    items = []
    for ft in rows:
        advance(db, ft, training, registry, evals)
        m = fts.measures(db, training, billing, tel, ft)
        o = ft_out(db, ft)
        judge = (o["evaluation"]["judge"] or {}).get("results") or {}
        items.append({"id": ft.id, "output_model_name": o["output_model_name"], "objective": o["objective"], "method": o["method"],
                      "base_model": o["base_model"], "status": o["status"], "gpu_type": m["gpu"]["type"], "gpu_count": m["gpu"]["count"],
                      "created_at": o["created_at"], "steps": m["throughput"]["steps"], "total_steps": m["throughput"]["total_steps"],
                      "trained_tokens": m["throughput"]["trained_tokens"],
                      "tokens_per_second_per_gpu": m["throughput"]["tokens_per_second_per_gpu"], "step_time_s": m["throughput"]["step_time_s"],
                      "mfu": m["mfu"]["value"], "goodput": m["goodput"]["value"], "sm_active": m["telemetry"].get("sm_active"),
                      "memory_used": m["telemetry"].get("memory_used"), "cost_so_far": m["cost"]["so_far"], "currency": m["cost"]["currency"],
                      "cost_per_million_training_tokens": m["cost"]["per_million_training_tokens"],
                      "held_out_loss": o["evaluation"]["held_out_loss"], "judge_win_rate": judge.get("win_rate"),
                      "insights": [i["code"] for i in m["insights"]]})
    return {"items": items, "measures": ["tokens_per_second_per_gpu", "step_time_s", "mfu", "goodput", "cost_so_far",
                                         "cost_per_million_training_tokens", "held_out_loss", "judge_win_rate"]}


@router.get("/fine-tunes/{fine_tune_id}/checkpoints")
def list_checkpoints(fine_tune_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                     training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
                     evals: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    advance(db, ft, training, registry, evals)
    return {"items": [fts.checkpoint_out(c) for c in fts.checkpoints(db, ft)]}


def _checkpoint(db: Session, ft: FineTune, checkpoint_id: str) -> TrainingCheckpoint:
    c = db.scalar(select(TrainingCheckpoint).where(TrainingCheckpoint.id == checkpoint_id, TrainingCheckpoint.fine_tune_id == ft.id,
                                                   TrainingCheckpoint.organisation_id == ft.organisation_id))
    if c is None:
        perm.deny("not_found", "Checkpoint not found", 404)
    return c


def _register_checkpoint(db: Session, registry: RegistryAdapter, evals: EvalAdapter, project: models.Project, user,
                         ft: FineTune, c: TrainingCheckpoint) -> models.ModelVersion:
    if c.model_version_id:
        return db.get(models.ModelVersion, c.model_version_id)
    job = db.get(models.TrainingJob, ft.training_job_id)
    model = db.get(models.Model, job.model_id)
    kind = methods.METHODS[ft.method]["result_kind"] if ft.method in methods.METHODS else "lora"
    version = reg.register_version(db, registry, model, user.email, artifact_uri=c.uri, kind=kind, dataset_id=job.dataset_id)
    c.model_version_id = version.id
    audit(db, user, "model_version.register", version.id, {"model_id": model.id, "version": version.version, "stage": "candidate",
                                                          "fine_tune_id": ft.id, "checkpoint_step": c.step})
    base = db.get(models.ModelVersion, job.base_model_version_id)
    try:                                   # evaluate it against the base, like a finished fine-tune
        with db.begin_nested():
            eval_svc.submit(db, evals, project, user.email, version, base, ft.eval_suite, ft.max_regression)
    except LifecycleError as e:
        audit(db, user, "evaluation.not_started", version.id, {"reason": e.code})
    return version


@router.post("/fine-tunes/{fine_tune_id}/checkpoints/{checkpoint_id}/register", status_code=201)
def register_checkpoint(fine_tune_id: str, checkpoint_id: str, project_id: str, user=Depends(current_user),
                        db: Session = Depends(get_db), registry: RegistryAdapter = Depends(get_registry),
                        evals: EvalAdapter = Depends(get_eval)):
    """Registers a checkpoint as a candidate version of the fine-tune's model and starts its evaluation."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    c = _checkpoint(db, ft, checkpoint_id)
    version = _register_checkpoint(db, registry, evals, project, user, ft, c)
    db.commit()
    from .models_routes import version_out
    return {"checkpoint": fts.checkpoint_out(c), "model_version": version_out(db, version)}


@router.post("/fine-tunes/{fine_tune_id}/checkpoints/{checkpoint_id}/deploy")
def deploy_checkpoint(fine_tune_id: str, checkpoint_id: str, project_id: str, body: schemas.CheckpointDeployIn,
                      user=Depends(current_user), db: Session = Depends(get_db), registry: RegistryAdapter = Depends(get_registry),
                      evals: EvalAdapter = Depends(get_eval), serving: ServingAdapter = Depends(get_serving),
                      gateway: GatewayAdapter = Depends(get_gateway)):
    """A LoRA checkpoint is hot-loaded onto a running deployment of its base (vLLM runtime LoRA, at most
    VLLM_MAX_LORAS per deployment); full and merged-QLoRA weights deploy to a dedicated deployment of their own. The
    checkpoint's version must have passed its evaluation gate (or the project must not require the gate)."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    perm.require(db, user, project_id, "create", "inference")
    ft = _ft(db, project, fine_tune_id)
    c = _checkpoint(db, ft, checkpoint_id)
    version = _register_checkpoint(db, registry, evals, project, user, ft, c)
    db.commit()
    ev = db.scalar(select(models.Evaluation).where(models.Evaluation.organisation_id == project.organisation_id,
                                                   models.Evaluation.model_version_id == version.id)
                   .order_by(models.Evaluation.created_at.desc()).limit(1))
    if ev is not None:
        eval_svc.reconcile(db, evals, ev)
        db.refresh(version)
    settings = lifecycle.settings_for(db, project)
    if version.stage == "candidate" and ev is not None and ev.gate_passed:
        lifecycle.approve(db, version, settings)
        audit(db, user, "model_version.stage", version.id, {"before": "candidate", "after": "approved", "checkpoint_id": c.id})
    if version.stage == "candidate" and settings.require_eval_gate:
        perm.deny("not_promotable", "The checkpoint's evaluation has not passed its gate yet; deploy it once it has", 409)
    if version.kind == "lora":
        if not body.endpoint_id:
            perm.deny("invalid_request", "A LoRA checkpoint loads onto a running deployment of its base: give endpoint_id", 422)
        from ..inference.control import AdapterIn, load_adapter
        name = body.adapter_name or f"ft-{ft.id[:6]}-s{c.step}"
        out = load_adapter(project.id, AdapterIn(endpoint_id=body.endpoint_id, model_version_id=version.id, name=name),
                           user=user, db=db, serving=serving)
        return {"mode": "lora_hot_load", "adapter": out, "model_version_id": version.id, "checkpoint_id": c.id}
    if (body.endpoint_id is None) == (body.new_endpoint is None):
        perm.deny("invalid_request", "Give endpoint_id or new_endpoint", 422)
    try:
        if body.endpoint_id:
            endpoint = db.scalar(select(models.Endpoint).where(
                models.Endpoint.id == body.endpoint_id, models.Endpoint.organisation_id == project.organisation_id,
                models.Endpoint.project_id == project.id, models.Endpoint.status != "deleted"))
            if endpoint is None:
                perm.deny("not_found", "Endpoint not found", 404)
        else:
            ne = body.new_endpoint
            endpoint = lifecycle.create_endpoint(db, serving, project, user, SimpleNamespace(
                name=ne.name, type="dedicated", gpu_type=ne.gpu_type, gpus_per_replica=ne.gpus_per_replica,
                min_replicas=ne.min_replicas, max_replicas=ne.max_replicas, engine="vllm", routing=None))
        lifecycle.deploy(db, serving, gateway, endpoint, version, db.get(models.Model, version.model_id), settings,
                         "replace", None, user.email)
    except LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    audit(db, user, "fine_tune.checkpoint.deploy", c.id, {"model_version_id": version.id, "endpoint_id": endpoint.id})
    db.commit()
    return {"mode": "dedicated", "endpoint": {"id": endpoint.id, "name": endpoint.name, "status": endpoint.status,
                                              "model": endpoint.model_name}, "model_version_id": version.id, "checkpoint_id": c.id}


@router.post("/fine-tunes/{fine_tune_id}/cancel")
def cancel(fine_tune_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
           training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
           evals: EvalAdapter = Depends(get_eval)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    job = db.get(models.TrainingJob, ft.training_job_id)
    try:
        train_svc.cancel(db, training, registry, job, evals)
    except LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    advance(db, ft, training, registry, evals)
    audit(db, user, "fine_tune.cancel", ft.id, {"training_job_id": job.id})
    db.commit()
    return ft_out(db, ft)


@router.post("/fine-tunes/{fine_tune_id}/resume", status_code=201)
def resume(fine_tune_id: str, project_id: str, body: schemas.ResumeIn, user=Depends(current_user), db: Session = Depends(get_db),
           training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
           storage: StorageAdapter = Depends(get_storage), billing: BillingAdapter = Depends(get_billing),
           evals: EvalAdapter = Depends(get_eval)):
    """A new fine-tune that continues from a checkpoint of a failed or cancelled one, with the same settings
    (optimizer state included), into a new version of the same model."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    advance(db, ft, training, registry, evals)
    job = db.get(models.TrainingJob, ft.training_job_id)
    if job.status not in ("failed", "cancelled"):
        perm.deny("not_resumable", f"The training job is {job.status}; resume a failed or cancelled one", 409)
    c = _checkpoint(db, ft, body.checkpoint_id)
    spec = fts.spec_row(db, ft)
    if spec is None:
        perm.deny("not_resumable", "This fine-tune predates checkpoints", 409)
    model = db.get(models.Model, job.model_id)
    req = schemas.FineTuneIn(base_model_version_id=job.base_model_version_id, dataset_id=job.dataset_id,
                             output_model_name=model.name, objective=spec.objective, method=spec.method, preset=spec.preset,
                             hyperparams=spec.hyperparams, gpu_type=job.gpu_type, gpu_count=body.gpu_count or job.gpu_count,
                             validation_dataset_id=spec.validation_dataset_id, validation_split=spec.validation_split,
                             teacher_model=spec.teacher_model, judge_model=spec.judge_model, min_win_rate=spec.min_win_rate,
                             eval_suite=ft.eval_suite, max_regression=ft.max_regression)
    new = fts.launch(db, training, registry, storage, billing, project, user, req, resume=c, stored_reward=spec.reward)
    audit(db, user, "fine_tune.resume", new.id, {"from_fine_tune_id": ft.id, "checkpoint_id": c.id, "step": c.step})
    db.commit()
    return ft_out(db, new)


@router.get("/fine-tunes/{fine_tune_id}/logs")
def logs(fine_tune_id: str, project_id: str, tail: int = Query(default=500, ge=1, le=5000), user=Depends(current_user),
         db: Session = Depends(get_db), training: TrainingAdapter = Depends(get_training)):
    """The trainer's log, read through the training adapter when asked; not stored."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    job = db.get(models.TrainingJob, ft.training_job_id)
    lines = list(training.logs(job.external_id)) if job.external_id else []
    return {"fine_tune_id": ft.id, "status": job.status, "lines": lines[-tail:]}


@router.get("/fine-tunes/{fine_tune_id}/manifest")
def manifest(fine_tune_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """The trainer configuration and the Kubernetes manifests TRAINING_ADAPTER=k8s applies for this job."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    r = trainer.render(fts.job_spec(db, ft))
    return {"fine_tune_id": ft.id, "framework": r["config"]["framework"], "config": r["config"], "manifests": r["manifests"],
            "manifests_yaml": r["manifests_yaml"]}


@router.post("/fine-tunes/{fine_tune_id}/judge", status_code=201)
def judge(fine_tune_id: str, project_id: str, body: schemas.JudgeIn, user=Depends(current_user), db: Session = Depends(get_db),
          training: TrainingAdapter = Depends(get_training), registry: RegistryAdapter = Depends(get_registry),
          evals: EvalAdapter = Depends(get_eval)):
    """Runs the LLM-as-judge comparison again, for example with another judge model. Scores only are kept."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    ft = _ft(db, project, fine_tune_id)
    advance(db, ft, training, registry, evals)
    if body.judge_model not in fts.chat_models():
        perm.deny("invalid_judge", "judge_model must be a serverless chat model", 422)
    job = db.get(models.TrainingJob, ft.training_job_id)
    if job.model_version_id is None:
        perm.deny("not_trained", "The fine-tune has no trained version yet", 409)
    run = fts.start_judge(db, evals, ft, db.get(models.ModelVersion, job.model_version_id), body.judge_model, user.email)
    db.commit()
    return fts.judge_out(run)


# ---- weights import (bring your own model or adapter) ----

def weights_out(w: WeightsImport) -> dict:
    return {"id": w.id, "project_id": w.project_id, "name": w.name, "source": w.source, "uri": w.uri, "revision": w.revision,
            "kind": w.kind, "licence_id": w.licence_id, "status": w.status, "checks": w.checks, "files": w.files,
            "architecture": w.architecture, "params_b": w.params_b, "base_model": w.base_model, "model_id": w.model_id,
            "model_version_id": w.model_version_id, "created_at": w.created_at.isoformat(), "created_by": w.created_by}


def weights_prefix(project: models.Project, name: str) -> str:
    return f"{project_prefix(project)}weights/{name}/"


@router.post("/weights-imports/uploads", status_code=201)
def weights_uploads(project_id: str, body: schemas.WeightsUploadIn, user=Depends(current_user), db: Session = Depends(get_db),
                    storage: StorageAdapter = Depends(get_storage)):
    """Pre-signed upload URLs for the files of a model or adapter, under the project's own prefix."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    prefix = weights_prefix(project, body.name)
    out = []
    for path in body.files:
        if ".." in path or path.startswith("/") or not path.strip():
            perm.deny("invalid_request", f"Bad file path {path!r}", 422)
        t = storage.upload_url(prefix + path)
        out.append({"path": path, "uri": t.uri, "url": t.url, "method": "PUT", "expires_at": t.expires_at})
    return {"uri": prefix, "uploads": out}


def _gather(body: schemas.WeightsImportIn, project: models.Project, storage: StorageAdapter, hub: HubAdapter) -> list[dict]:
    pins = {f.path: f.sha256 for f in body.files}
    if body.source == "s3":
        prefix = project_prefix(project)
        if not body.uri.startswith(prefix) or ".." in body.uri:
            perm.deny("uri_outside_project", f"Import only from under {prefix}", 422)
        if not body.files:
            perm.deny("invalid_request", "List the files to import, each .safetensors file with its sha256", 422)
        base = body.uri if body.uri.endswith("/") else body.uri + "/"
        return [{"path": f.path, "data": storage.read_bytes(base + f.path), "pinned": f.sha256, "hub_sha256": None}
                for f in body.files if ".." not in f.path]
    if not body.uri.startswith("hf://") or body.uri.count("/") != 3:
        perm.deny("invalid_request", "A Hugging Face source is hf://<owner>/<repo>", 422)
    if not body.revision:
        perm.deny("invalid_request", "Pin a Hugging Face import to a 40-character commit (revision)", 422)
    repo = body.uri.removeprefix("hf://")
    try:
        listed = hub.list_files(repo, body.revision)
    except SourceError as e:
        perm.deny("source_unavailable", str(e), 502)
    return [{"path": f["path"], "data": hub.read(repo, body.revision, f["path"]), "pinned": pins.get(f["path"]),
             "hub_sha256": f.get("sha256")} for f in listed]


@router.post("/weights-imports", status_code=201)
def import_weights(project_id: str, body: schemas.WeightsImportIn, user=Depends(current_user), db: Session = Depends(get_db),
                   storage: StorageAdapter = Depends(get_storage), registry: RegistryAdapter = Depends(get_registry)):
    """Checks a model or LoRA adapter (safetensors only, SHA-256 pins, header, architecture, licence) and, when every
    check passes, registers it as a candidate version with its licence recorded. A refused import is kept with the
    checks that failed so the console can show why."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    if db.scalar(select(models.Model.id).where(models.Model.organisation_id == project.organisation_id,
                                               models.Model.project_id == project.id, models.Model.name == body.name)):
        perm.deny("already_exists", "A model with this name exists in the project", 409)
    files = _gather(body, project, storage, get_hub())
    report = wts.inspect(files, body.kind, body.licence_id, config.VLLM_MAX_LORA_RANK)
    w = WeightsImport(organisation_id=project.organisation_id, project_id=project.id, name=body.name, source=body.source,
                      uri=body.uri, revision=body.revision, kind=body.kind, licence_id=body.licence_id,
                      status="imported" if report["passed"] else "refused", checks=report["checks"], files=report["files"],
                      architecture=report["architecture"], params_b=report["params_b"], base_model=report["base_model"],
                      spec=report["spec"], created_by=user.email)
    db.add(w)
    db.flush()
    if report["passed"]:
        base_hf = methods.by_hf_id(report["base_model"]).hf_id if body.kind == "lora" else None
        model = reg.create_model(db, registry, project, user, name=body.name, source="uploaded", base_model=base_hf,
                                 description=body.description or f"Imported from {body.uri}")
        uri = f"{body.uri}@{body.revision}" if body.revision else body.uri
        version = reg.register_version(db, registry, model, user.email, artifact_uri=uri, kind=body.kind)
        weights_sha = next((f["sha256"] for f in report["files"] if f["path"].endswith(".safetensors")), None)
        db.add(ModelProvenance(model_id=model.id, organisation_id=project.organisation_id, project_id=project.id,
                               licence_id=body.licence_id, source_repo=body.uri, revision=body.revision, sha256=weights_sha,
                               model_card={"architecture": report["architecture"], "parameters_b": report["params_b"],
                                           "files": len(report["files"])}, recorded_by=user.email))
        w.model_id, w.model_version_id = model.id, version.id
    audit(db, user, "weights.import", w.id, {"after": {"name": w.name, "source": w.source, "status": w.status,
                                                       "failed": [c["check"] for c in w.checks if not c["passed"]]}})
    db.commit()
    return weights_out(w)


@router.get("/weights-imports")
def list_imports(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                 user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = (select(WeightsImport).where(WeightsImport.organisation_id == user.organisation_id, WeightsImport.project_id == project.id)
         .order_by(WeightsImport.created_at.desc(), WeightsImport.id))
    return page(db, q, limit, cursor, weights_out)


@router.get("/weights-imports/{import_id}")
def get_import(import_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return weights_out(load(db, WeightsImport, import_id, project, "Weights import"))


__all__ = ["router", "status_of"]
