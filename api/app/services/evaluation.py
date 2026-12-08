"""Evaluations against a baseline, and SPEC.md section 8, event 2 (an evaluation finishes)."""
import threading
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..adapters.evaluation import SUITES, EvalAdapter, EvalSpec, EvalTarget
from . import lifecycle, registry as reg
from .lifecycle import LifecycleError

ACTIVE = ("queued", "running")
_lock = threading.Lock()


def _ts(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, timezone.utc) if value else None


def _audit(db, organisation_id, actor, action, target, detail=None):
    db.add(models.AuditLog(organisation_id=organisation_id, actor=actor, action=action, target=target, detail=detail))


def _target(db: Session, version: models.ModelVersion) -> EvalTarget:
    model = db.get(models.Model, version.model_id)
    return EvalTarget(version.artifact_uri, version.kind, model.base_model)


def default_baseline(db: Session, project: models.Project, version: models.ModelVersion) -> models.ModelVersion | None:
    """The base a fine-tuned version was trained from; otherwise the model's live, then latest approved, version."""
    if version.job_id:
        job = db.get(models.TrainingJob, version.job_id)
        if job is not None:
            return reg.get_version(db, project, job.base_model_version_id)
    for stage in ("live", "approved"):
        other = db.scalar(select(models.ModelVersion).where(
            models.ModelVersion.model_id == version.model_id, models.ModelVersion.id != version.id,
            models.ModelVersion.stage == stage).order_by(models.ModelVersion.version.desc()).limit(1))
        if other is not None:
            return other
    return None


def submit(db: Session, adapter: EvalAdapter, project: models.Project, actor: str, version: models.ModelVersion,
           baseline: models.ModelVersion | None, suite: str, max_regression: float | None) -> models.Evaluation:
    if version.organisation_id is None:
        raise LifecycleError(409, "catalogue_version", "Catalogue versions are evaluated by Sharon AI; use one as the baseline")
    if version.stage not in ("candidate", "approved"):
        raise LifecycleError(409, "invalid_stage", f"A {version.stage} version cannot be evaluated")
    if not lifecycle.has_cluster(db, project):
        raise LifecycleError(409, "no_cluster", "Evaluation needs a cluster attached to the project (SPEC.md 15.2)")
    baseline = baseline or default_baseline(db, project, version)
    if baseline is None:
        raise LifecycleError(422, "baseline_required", "No baseline found; give baseline_version_id")
    if baseline.id == version.id:
        raise LifecycleError(422, "invalid_request", "A version cannot be its own baseline")
    settings = lifecycle.settings_for(db, project)
    ev = models.Evaluation(organisation_id=project.organisation_id, project_id=project.id, model_version_id=version.id,
                           baseline_version_id=baseline.id, suite=suite, tasks=SUITES[suite],
                           max_regression=settings.max_regression if max_regression is None else max_regression,
                           created_by=actor)
    db.add(ev)
    db.flush()
    ev.external_id = adapter.submit(EvalSpec(project.organisation_id, project.id, ev.id, _target(db, version),
                                             _target(db, baseline), list(ev.tasks)))
    _audit(db, project.organisation_id, actor, "evaluation.create", ev.id,
           {"model_version_id": version.id, "baseline_version_id": baseline.id, "suite": suite})
    return ev


def gate(results: dict, tasks: list[str], max_regression: float) -> tuple[bool, dict]:
    """Passes when no task scores more than `max_regression` below the baseline."""
    rows, passed = {}, True
    for t in tasks:
        c, b = results["candidate"].get(t), results["baseline"].get(t)
        ok = c is not None and b is not None and c >= b - max_regression
        passed &= ok
        rows[t] = {"candidate": c, "baseline": b, "delta": None if c is None or b is None else round(c - b, 4), "passed": ok}
    return passed, rows


def reconcile(db: Session, adapter: EvalAdapter, ev: models.Evaluation) -> None:
    with _lock:
        db.refresh(ev)
        if ev.status not in ACTIVE:
            return
        st = adapter.status(ev.external_id)
        before = ev.status
        ev.status, ev.message = st.state, st.message
        ev.started_at = ev.started_at or _ts(st.started_at)
        ev.finished_at = ev.finished_at or _ts(st.finished_at)
        if before != ev.status:
            _audit(db, ev.organisation_id, "reconciler", "evaluation.status", ev.id, {"before": before, "after": ev.status})
        if ev.status == "succeeded":
            _finish(db, ev, st.results)
        db.commit()


def _finish(db: Session, ev: models.Evaluation, results: dict) -> None:
    """SPEC.md 8, event 2: store results, set gate_passed, then approve (if auto_approve) or reject the candidate."""
    passed, rows = gate(results, ev.tasks, ev.max_regression)
    ev.results, ev.gate_passed = {"tasks": rows, "max_regression": ev.max_regression}, passed
    version = db.get(models.ModelVersion, ev.model_version_id)
    version.eval_id = ev.id
    settings = db.get(models.ProjectSettings, ev.project_id)
    before = version.stage
    if version.stage == "candidate":
        if not passed:
            version.stage = "rejected"
        elif settings is not None and settings.auto_approve:
            version.stage = "approved"
    if version.stage != before:
        _audit(db, ev.organisation_id, "reconciler", "model_version.stage", version.id,
               {"before": before, "after": version.stage, "evaluation_id": ev.id})


def reconcile_all(db: Session, adapter: EvalAdapter) -> int:
    pending = list(db.scalars(select(models.Evaluation).where(models.Evaluation.status.in_(ACTIVE))))
    for ev in pending:
        reconcile(db, adapter, ev)
    return len(pending)


def start_default(db: Session, adapter: EvalAdapter, version: models.ModelVersion) -> None:
    """SPEC.md 8, event 1: after training, start the project's default evaluation if it has one."""
    project = db.get(models.Project, version.project_id)
    settings = db.get(models.ProjectSettings, project.id)
    if settings is None or not settings.default_eval_suite:
        return
    try:
        with db.begin_nested():
            submit(db, adapter, project, "reconciler", version, None, settings.default_eval_suite, None)
    except LifecycleError as e:
        _audit(db, project.organisation_id, "reconciler", "evaluation.not_started", version.id, {"reason": e.code})
