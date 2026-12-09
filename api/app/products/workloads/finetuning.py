"""Fine-tuning service (docs/FINE-TUNING.md): checks a request against the method, dataset, hyperparameter, sizing and
reward rules of app/finetuning, prices it through the BillingAdapter, submits it through services.training, and keeps
its numeric metrics, checkpoints and LLM-judge result. Every query filters on organisation and project.
"""
import hashlib
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import config, models, permissions as perm
from ...adapters.billing import BillingAdapter
from ...adapters.evaluation import EvalAdapter, EvalTarget, JudgeSpec
from ...adapters.registry import RegistryAdapter
from ...adapters.storage import StorageAdapter
from ...adapters.training import TrainingAdapter, TrainingJobSpec
from ...finetuning import cost, hyperparams as hpm, methods, reward as rwd, sizing
from ...finetuning.methods import BaseSpec
from ...services import evaluation as eval_svc, training as train_svc
from ...services.datasets import FORMAT_KIND
from ...services.lifecycle import LifecycleError
from ..inference.catalogue import published_serverless
from . import kueue
from .tables import FineTune, FineTuneSpec, JudgeRun, TrainingCheckpoint, TrainingMetric, WeightsImport

DEFAULT_JUDGE = "llama-3.3-70b-instruct"
DEFAULT_AVG_TOKENS = 256


def fail(code: str, message: str, status: int = 422, errors: list | None = None):
    detail = {"code": code, "message": message}
    if errors is not None:
        detail["errors"] = errors
    raise HTTPException(status, detail=detail)


def chat_models() -> set[str]:
    """Serverless chat models a judge or teacher can be (published, licence approved)."""
    return {n for n, m in published_serverless().items() if m["type"] == "chat"}


def spec_for(db: Session, project: models.Project, model: models.Model) -> BaseSpec | None:
    if model.source == "catalogue" and model.name in methods.BASE_MODELS:
        return methods.BASE_MODELS[model.name]
    imp = db.scalar(select(WeightsImport).where(WeightsImport.organisation_id == project.organisation_id,
                                                WeightsImport.model_id == model.id, WeightsImport.status == "imported"))
    if imp is not None and imp.spec:
        return BaseSpec(**{**imp.spec, "name": model.name, "hf_id": imp.uri})
    known = methods.by_hf_id(model.base_model)
    return known


def base_of(db: Session, project: models.Project, version_id: str) -> tuple[models.ModelVersion, models.Model, BaseSpec]:
    from ...services import registry as reg
    version = reg.get_version(db, project, version_id)
    if version is None:
        fail("not_found", "Base model version not found", 404)
    if version.kind != "full":
        fail("invalid_request", "Fine-tune from a full model, not from a LoRA adapter")
    model = db.get(models.Model, version.model_id)
    spec = spec_for(db, project, model)
    if spec is None:
        fail("unsupported_base_model", f"{model.name} has no architecture the trainer supports; import it with its config.json")
    return version, model, spec


def _dataset(db: Session, project: models.Project, dataset_id: str, kind: str, what: str) -> models.Dataset:
    d = db.scalar(select(models.Dataset).where(models.Dataset.id == dataset_id, models.Dataset.organisation_id == project.organisation_id,
                                               models.Dataset.project_id == project.id))
    if d is None:
        fail("not_found", f"{what} not found", 404)
    if d.status != "ready":
        fail("dataset_not_ready", f"{what} is {d.status}", 409)
    have = FORMAT_KIND.get(d.format, "chat")
    if have != kind:
        fail("wrong_dataset_kind", f"{what} holds {have} data; this method needs a {kind} dataset")
    return d


def plan(db: Session, billing: BillingAdapter, project: models.Project, body, *, stored_reward: dict | None = None) -> dict:
    """Everything decided before launch: the base, datasets, hyperparameters, sizing, steps and the cost estimate.
    Raises HTTP errors with the reason; used by both the estimate and the launch."""
    version, model, spec = base_of(db, project, body.base_model_version_id)
    why = methods.support(spec, body.objective, body.method)
    if why:
        fail("method_not_supported", f"{methods.OBJECTIVES[body.objective]['name']} with {methods.METHODS[body.method]['name']} "
             f"on {model.name}: {why}")
    try:
        hp = hpm.resolve(body.objective, body.method, spec, body.hyperparams, body.preset)
    except hpm.HyperparamError as e:
        fail("invalid_hyperparameters", str(e), errors=e.errors)
    kind = methods.OBJECTIVES[body.objective]["dataset_format"]
    dataset = _dataset(db, project, body.dataset_id, kind, "Dataset")
    validation = None
    if body.validation_dataset_id:
        if body.validation_split:
            fail("invalid_request", "Give validation_dataset_id or validation_split, not both")
        validation = _dataset(db, project, body.validation_dataset_id, kind, "Validation dataset")
    chat = chat_models()
    reward = None
    if body.objective == "rft":
        if stored_reward is not None:
            reward = stored_reward
        else:
            try:
                reward = rwd.validate(body.reward, chat)
            except rwd.RewardError as e:
                fail("invalid_reward", str(e))
            stats = (dataset.validation or {}).get("shape", {})
            if rwd.needs_reference(reward) and stats.get("without_reference", 0):
                fail("reference_missing", f"{stats['without_reference']} row(s) have no `reference`, which exact-match and "
                     "numeric graders compare against")
    elif body.reward is not None:
        fail("invalid_request", "reward is only for reinforcement fine-tuning (objective rft)")
    teacher = None
    if body.objective == "distillation":
        if body.teacher_model not in chat:
            fail("invalid_teacher", f"teacher_model must be a serverless chat model ({', '.join(sorted(chat))})")
        t = methods.BASE_MODELS.get(body.teacher_model)
        if t is not None and t.params_b <= spec.params_b:
            fail("invalid_teacher", f"the teacher ({t.params_b:g}B) must be larger than the student ({spec.params_b:g}B)")
        teacher = body.teacher_model
    elif body.teacher_model:
        fail("invalid_request", "teacher_model is only for distillation")
    has_validation = bool(validation or body.validation_split)
    judge = body.judge_model
    if judge is not None and judge not in chat:
        fail("invalid_judge", f"judge_model must be a serverless chat model ({', '.join(sorted(chat))})")
    if judge is None and has_validation and body.objective not in ("pretrain",) and DEFAULT_JUDGE in chat:
        judge = DEFAULT_JUDGE
    if judge and not has_validation:
        fail("invalid_request", "The judge compares answers on validation prompts: give a validation dataset or split")
    if body.min_win_rate is not None and not judge:
        fail("invalid_request", "min_win_rate needs a judge_model and validation prompts")
    try:
        sz = sizing.plan(spec, body.objective, body.method, hp, body.gpu_type)
        gpus = body.gpu_count or sz["min_gpus"]
        if gpus < sz["min_gpus"]:
            fail("insufficient_gpus", f"{model.name} with {methods.METHODS[body.method]['name']} needs at least "
                 f"{sz['min_gpus']} {body.gpu_type} GPUs ({sz['memory_gb']['total']:.0f} GB)")
        nodes, gpn = sizing.layout(gpus)
    except sizing.SizingError as e:
        fail("sizing_failed", str(e))
    rows = int((dataset.rows or 0) * (1 - body.validation_split))
    avg = float((dataset.validation or {}).get("avg_row_tokens") or DEFAULT_AVG_TOKENS)
    tokens = sizing.training_tokens(body.objective, hp, rows, avg)
    steps = sizing.total_steps(body.objective, hp, rows)
    hours = sizing.gpu_hours(spec, body.objective, body.method, body.gpu_type, gpus, tokens)
    teacher_tokens = (int(rows * avg), int(rows * hp["teacher_max_tokens"] / 2)) if teacher else None
    estimate = cost.estimate(billing, project.organisation_id, body.gpu_type, hours, tokens, teacher_tokens)
    estimate["hours"] = round(hours / gpus, 2)
    # Wall seconds of optimizer work alone at the sizing MFU (the estimate less its start-up allowance).
    estimate["compute_seconds"] = round(max(hours / gpus - sizing.STARTUP_HOURS, 0) * 3600, 1)
    return {"version": version, "model": model, "spec": spec, "hyperparams": hp, "dataset": dataset, "validation": validation,
            "reward": reward, "teacher": teacher, "judge": judge,
            "sizing": {**sz, "gpu_count": gpus, "num_nodes": nodes, "gpus_per_node": gpn}, "rows": rows,
            "total_steps": steps, "estimate": estimate}


def plan_out(p: dict, body) -> dict:
    return {"objective": body.objective, "method": body.method, "preset": body.preset,
            "base_model": {"name": p["model"].name, "params_b": p["spec"].params_b, "architecture": p["spec"].architecture},
            "hyperparams": p["hyperparams"], "sizing": p["sizing"], "train_rows": p["rows"], "total_steps": p["total_steps"],
            "judge_model": p["judge"], "teacher_model": p["teacher"], "estimate": p["estimate"]}


def namespace_of(db: Session, project: models.Project) -> str:
    if config.TRAINING_NAMESPACE:
        return config.TRAINING_NAMESPACE
    ns = db.scalar(select(models.ProjectCluster.namespace).where(models.ProjectCluster.project_id == project.id).limit(1))
    return ns or f"p-{kueue.short(project.id)}"


def _write_rubrics(storage: StorageAdapter, run_dir: str, reward: dict) -> dict:
    uris = {}
    for i, g in enumerate(reward["graders"]):
        if g["type"] == "llm_judge" and "rubric" in g:
            uri = f"{run_dir}/reward/rubric-{i}.txt"
            data = g["rubric"].encode()
            storage.put(uri, data)
            uris[i] = (uri, hashlib.sha256(data).hexdigest())
    return rwd.stored(reward, uris)


def run_key(db: Session, job: models.TrainingJob) -> str:
    """A stable name for one run: project / output model / which run of that model it is (1, 2, ...). The mock trainer
    and the mock telemetry seed their variation with it, so a run's measures are the same on every read."""
    project = db.get(models.Project, job.project_id)
    model = db.get(models.Model, job.model_id)
    ids = list(db.scalars(select(models.TrainingJob.id).where(models.TrainingJob.organisation_id == job.organisation_id,
                                                              models.TrainingJob.model_id == job.model_id)
                          .order_by(models.TrainingJob.created_at, models.TrainingJob.id)))
    n = ids.index(job.id) + 1 if job.id in ids else len(ids) + 1
    return f"{project.name if project else job.project_id}/{model.name if model else job.model_id}/{n}"


def launch(db: Session, training: TrainingAdapter, registry: RegistryAdapter, storage: StorageAdapter, billing: BillingAdapter,
           project: models.Project, user: models.User, body, *, resume: TrainingCheckpoint | None = None,
           stored_reward: dict | None = None) -> FineTune:
    p = plan(db, billing, project, body, stored_reward=stored_reward)
    sz = p["sizing"]
    state: dict = {}

    def prepare(job: models.TrainingJob) -> dict:
        run_dir = job.output_uri.rsplit("/", 1)[0]
        reward = p["reward"]
        if reward is not None and stored_reward is None:
            reward = _write_rubrics(storage, run_dir, reward)
        state.update(run_dir=run_dir, reward=reward)
        return dict(objective=body.objective, dataset_kind=methods.OBJECTIVES[body.objective]["dataset_format"],
                    validation_uri=p["validation"].uri if p["validation"] else None, validation_split=body.validation_split,
                    reward=reward, teacher_model=p["teacher"], num_nodes=sz["num_nodes"],
                    resume_from=resume.uri if resume else None, resume_step=resume.step if resume else 0,
                    total_steps=max(p["total_steps"], (resume.step + 1) if resume else 0),
                    namespace=namespace_of(db, project), queue=kueue.LOCAL_QUEUE, template=p["spec"].template,
                    run_dir=run_dir, params_b=p["spec"].params_b,
                    training_tokens=int(p["estimate"].get("training_tokens") or 0),
                    training_seconds=float(p["estimate"].get("compute_seconds") or 0), seed=run_key(db, job))

    args = SimpleNamespace(dataset_id=p["dataset"].id, base_model_version_id=p["version"].id,
                           output_model_name=body.output_model_name, method=body.method, gpu_type=body.gpu_type,
                           gpu_count=sz["gpu_count"])
    try:
        job = train_svc.submit(db, training, registry, project, user, args, hyperparams=p["hyperparams"], prepare=prepare)
    except LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    ft = FineTune(organisation_id=project.organisation_id, project_id=project.id, training_job_id=job.id, method=body.method,
                  eval_suite=body.eval_suite, max_regression=body.max_regression, created_by=user.email)
    db.add(ft)
    db.flush()
    db.add(FineTuneSpec(fine_tune_id=ft.id, organisation_id=project.organisation_id, project_id=project.id,
                        objective=body.objective, method=body.method, preset=body.preset, hyperparams=p["hyperparams"],
                        validation_dataset_id=p["validation"].id if p["validation"] else None,
                        validation_split=body.validation_split, reward=state["reward"], teacher_model=p["teacher"],
                        judge_model=p["judge"], min_win_rate=body.min_win_rate, sizing=sz, estimate=p["estimate"],
                        total_steps=p["total_steps"], run_dir=state["run_dir"],
                        resumed_from_checkpoint_id=resume.id if resume else None))
    db.flush()
    return ft


def spec_row(db: Session, ft: FineTune) -> FineTuneSpec | None:
    return db.scalar(select(FineTuneSpec).where(FineTuneSpec.fine_tune_id == ft.id, FineTuneSpec.organisation_id == ft.organisation_id))


def job_spec(db: Session, ft: FineTune) -> TrainingJobSpec:
    """The TrainingJobSpec as submitted, rebuilt from the rows (for the manifest view)."""
    job = db.get(models.TrainingJob, ft.training_job_id)
    s = spec_row(db, ft)
    dataset = db.get(models.Dataset, job.dataset_id)
    validation = db.get(models.Dataset, s.validation_dataset_id) if s and s.validation_dataset_id else None
    resume = db.get(TrainingCheckpoint, s.resumed_from_checkpoint_id) if s and s.resumed_from_checkpoint_id else None
    project = db.get(models.Project, ft.project_id)
    base_model = db.get(models.Model, db.get(models.ModelVersion, job.base_model_version_id).model_id)
    base = spec_for(db, project, base_model)
    objective = s.objective if s else "sft"
    return TrainingJobSpec(ft.organisation_id, ft.project_id, job.id, job.base_model, dataset.uri, job.method, job.hyperparams,
                           job.gpu_type, job.gpu_count, job.output_uri, objective=objective,
                           dataset_kind=methods.OBJECTIVES[objective]["dataset_format"],
                           validation_uri=validation.uri if validation else None, validation_split=s.validation_split if s else 0.0,
                           reward=s.reward if s else None, teacher_model=s.teacher_model if s else None,
                           num_nodes=(s.sizing or {}).get("num_nodes", 1) if s else 1,
                           resume_from=resume.uri if resume else None, resume_step=resume.step if resume else 0,
                           total_steps=s.total_steps if s else 0, namespace=namespace_of(db, project), queue=kueue.LOCAL_QUEUE,
                           template=base.template if base else "default", run_dir=s.run_dir if s else job.output_uri.rsplit("/", 1)[0],
                           params_b=base.params_b if base else 0.0,
                           training_tokens=int(((s.estimate or {}).get("training_tokens") or 0) if s else 0),
                           training_seconds=float(((s.estimate or {}).get("compute_seconds") or 0) if s else 0),
                           seed=run_key(db, job))


# ---- monitoring ----

def sync(db: Session, training: TrainingAdapter, ft: FineTune, job: models.TrainingJob) -> None:
    """Copies new metric points and checkpoints from the trainer (numbers and URIs only)."""
    if not job.external_id:
        return
    have = db.scalar(select(func.max(TrainingMetric.step)).where(TrainingMetric.fine_tune_id == ft.id,
                                                                 TrainingMetric.organisation_id == ft.organisation_id)) or -1
    for point in training.metrics(job.external_id):
        if point["step"] > have:
            values = {k: v for k, v in point.items() if k != "step" and isinstance(v, (int, float)) and not isinstance(v, bool)}
            db.add(TrainingMetric(organisation_id=ft.organisation_id, project_id=ft.project_id, fine_tune_id=ft.id,
                                  step=point["step"], values=values))
    steps = set(db.scalars(select(TrainingCheckpoint.step).where(TrainingCheckpoint.fine_tune_id == ft.id,
                                                                 TrainingCheckpoint.organisation_id == ft.organisation_id)))
    for c in training.checkpoints(job.external_id):
        if c["step"] not in steps:
            db.add(TrainingCheckpoint(organisation_id=ft.organisation_id, project_id=ft.project_id, fine_tune_id=ft.id,
                                      step=c["step"], eval_loss=c.get("eval_loss"), uri=c["uri"], size_bytes=c.get("size_bytes") or 0))
            steps.add(c["step"])
    db.flush()


def series(db: Session, ft: FineTune) -> dict:
    rows = list(db.scalars(select(TrainingMetric).where(TrainingMetric.fine_tune_id == ft.id,
                                                        TrainingMetric.organisation_id == ft.organisation_id)
                           .order_by(TrainingMetric.step)))
    out: dict[str, list] = {}
    for r in rows:
        for k, v in r.values.items():
            out.setdefault(k, []).append([r.step, v])
    return out


def latest(db: Session, ft: FineTune) -> dict | None:
    r = db.scalar(select(TrainingMetric).where(TrainingMetric.fine_tune_id == ft.id, TrainingMetric.organisation_id == ft.organisation_id)
                  .order_by(TrainingMetric.step.desc()).limit(1))
    return {"step": r.step, **r.values} if r else None


def held_out_loss(db: Session, ft: FineTune) -> float | None:
    r = db.scalar(select(TrainingCheckpoint).where(TrainingCheckpoint.fine_tune_id == ft.id,
                                                   TrainingCheckpoint.organisation_id == ft.organisation_id,
                                                   TrainingCheckpoint.eval_loss.is_not(None))
                  .order_by(TrainingCheckpoint.step.desc()).limit(1))
    return r.eval_loss if r else None


def checkpoints(db: Session, ft: FineTune) -> list[TrainingCheckpoint]:
    return list(db.scalars(select(TrainingCheckpoint).where(TrainingCheckpoint.fine_tune_id == ft.id,
                                                            TrainingCheckpoint.organisation_id == ft.organisation_id)
                           .order_by(TrainingCheckpoint.step)))


def measures(db: Session, training: TrainingAdapter, billing: BillingAdapter, telemetry, ft: FineTune) -> dict:
    """Training measures and insights for one fine-tune (app/finetuning/measures.py, docs/MEASUREMENTS.md)."""
    from ...finetuning import measures as msr, trainer
    job = db.get(models.TrainingJob, ft.training_job_id)
    s = spec_row(db, ft)
    project = db.get(models.Project, ft.project_id)
    base_model = db.get(models.Model, db.get(models.ModelVersion, job.base_model_version_id).model_id)
    base = spec_for(db, project, base_model)
    resume = db.get(TrainingCheckpoint, s.resumed_from_checkpoint_id) if s and s.resumed_from_checkpoint_id else None
    points = [{"step": step, **vals} for step, vals in
              ((r.step, r.values) for r in db.scalars(select(TrainingMetric).where(
                  TrainingMetric.fine_tune_id == ft.id, TrainingMetric.organisation_id == ft.organisation_id)
                  .order_by(TrainingMetric.step)))]
    now = training.clock() if hasattr(training, "clock") else datetime.now(timezone.utc).timestamp()
    submitted = started = finished = None
    if job.external_id:
        try:
            submitted = training.submitted_at(job.external_id)
            st = training.status(job.external_id)
            started, finished = st.started_at, st.finished_at
        except Exception:                      # the training system is unreachable: measures from what is stored
            started = job.started_at.timestamp() if job.started_at else None
            finished = job.finished_at.timestamp() if job.finished_at else None
    running = job.status == "running"
    pod = trainer.job_name(SimpleNamespace(job_id=job.id))
    tel = msr.telemetry_for(telemetry, job.id, pod, job.gpu_type, job.gpu_count, started,
                            finished if finished is not None else now, running, seed=run_key(db, job))
    hp = (s.hyperparams if s else job.hyperparams) or {}
    return {"fine_tune_id": ft.id, "objective": s.objective if s else "sft", "method": ft.method,
            **msr.compute(objective=s.objective if s else "sft", method=ft.method, params_b=base.params_b if base else 0.0,
                          gpu_type=job.gpu_type, gpus=job.gpu_count, state=job.status, points=points,
                          first_step=resume.step if resume else 0, total_steps=s.total_steps if s else 0,
                          checkpoint_every=hp.get("checkpoint_every_steps"), submitted=submitted, started=started,
                          finished=finished, now=now, telemetry=tel,
                          cost_now=cost.actual(billing, ft.organisation_id, job.gpu_type, job.gpu_seconds),
                          estimate=s.estimate if s else None)}


# ---- LLM-as-judge ----

def latest_judge(db: Session, ft: FineTune) -> JudgeRun | None:
    return db.scalar(select(JudgeRun).where(JudgeRun.fine_tune_id == ft.id, JudgeRun.organisation_id == ft.organisation_id)
                     .order_by(JudgeRun.created_at.desc()).limit(1))


def start_judge(db: Session, evals: EvalAdapter, ft: FineTune, version: models.ModelVersion, judge_model: str, actor: str) -> JudgeRun:
    job = db.get(models.TrainingJob, ft.training_job_id)
    s = spec_row(db, ft)
    base_v = db.get(models.ModelVersion, job.base_model_version_id)
    base_m = db.get(models.Model, base_v.model_id)
    cand_m = db.get(models.Model, version.model_id)
    prompts = (db.get(models.Dataset, s.validation_dataset_id).uri if s and s.validation_dataset_id
               else db.get(models.Dataset, job.dataset_id).uri)
    run = JudgeRun(organisation_id=ft.organisation_id, project_id=ft.project_id, fine_tune_id=ft.id, model_version_id=version.id,
                   judge_model=judge_model, created_by=actor)
    db.add(run)
    db.flush()
    run.external_id = evals.judge(JudgeSpec(ft.organisation_id, ft.project_id, run.id,
                                            EvalTarget(version.artifact_uri, version.kind, cand_m.base_model),
                                            EvalTarget(base_v.artifact_uri, base_v.kind, base_m.base_model), prompts, judge_model))
    db.add(models.AuditLog(organisation_id=ft.organisation_id, actor=actor, action="fine_tune.judge", target=ft.id,
                           detail={"judge_run_id": run.id, "judge_model": judge_model}))
    return run


def reconcile_judge(db: Session, evals: EvalAdapter, run: JudgeRun) -> None:
    if run.status not in ("queued", "running"):
        return
    st = evals.judge_status(run.external_id)
    run.status, run.message = st.state, st.message
    if st.state == "succeeded":
        run.results = {k: v for k, v in st.results.items() if isinstance(v, (int, float, bool)) or k == "judge_model"}
        run.finished_at = datetime.now(timezone.utc)
    elif st.state == "failed":
        run.finished_at = datetime.now(timezone.utc)


def judge_out(run: JudgeRun | None) -> dict | None:
    if run is None:
        return None
    return {"id": run.id, "judge_model": run.judge_model, "status": run.status, "message": run.message, "results": run.results,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None}


def checkpoint_out(c: TrainingCheckpoint) -> dict:
    return {"id": c.id, "fine_tune_id": c.fine_tune_id, "step": c.step, "eval_loss": c.eval_loss, "uri": c.uri,
            "size_bytes": c.size_bytes, "model_version_id": c.model_version_id, "created_at": c.created_at.isoformat()}


def spec_out(s: FineTuneSpec | None) -> dict | None:
    if s is None:
        return None
    return {"objective": s.objective, "method": s.method, "preset": s.preset, "hyperparams": s.hyperparams,
            "validation_dataset_id": s.validation_dataset_id, "validation_split": s.validation_split, "reward": s.reward,
            "teacher_model": s.teacher_model, "judge_model": s.judge_model, "min_win_rate": s.min_win_rate, "sizing": s.sizing,
            "estimate": s.estimate, "total_steps": s.total_steps, "resumed_from_checkpoint_id": s.resumed_from_checkpoint_id}
