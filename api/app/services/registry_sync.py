"""Mirrors model version stage changes to the registry (SPEC.md 7: RegistryAdapter.set_stage).

The console owns stages (SPEC.md 17.2); MLflow holds a copy as the `console.stage` tag. Changes are collected when the
session flushes and sent after it commits, so a rolled-back change never reaches MLflow. A registry error is logged and
does not undo the console's change.
"""
import logging

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from .. import models

log = logging.getLogger("registry_sync")
KEY = "registry_stage_changes"


@event.listens_for(Session, "after_flush")
def _collect(session: Session, _ctx) -> None:
    for obj in list(session.dirty) + list(session.new):
        if not isinstance(obj, models.ModelVersion) or obj.organisation_id is None:
            continue
        hist = inspect(obj).attrs.stage.history
        if obj in session.new or hist.has_changes():
            model = session.get(models.Model, obj.model_id)
            if model is not None:
                session.info.setdefault(KEY, {})[(model.mlflow_name, obj.registry_version)] = obj.stage


@event.listens_for(Session, "after_commit")
def _send(session: Session) -> None:
    changes = session.info.pop(KEY, {})
    if not changes:
        return
    from ..adapters.registry import get_registry
    registry = get_registry()
    for (name, number), stage in changes.items():
        try:
            registry.set_stage(name, number, stage)
        except Exception:
            log.exception("could not mirror stage %s for %s v%s to the registry", stage, name, number)


@event.listens_for(Session, "after_rollback")
def _drop(session: Session) -> None:
    session.info.pop(KEY, None)
