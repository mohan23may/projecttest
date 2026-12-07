"""Model and version queries with tenant isolation applied in one place (SPEC.md section 13).

Every read goes through these functions. A project sees the shared catalogue plus its own models, and nothing from
another project or organisation.
"""
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from .. import models
from ..adapters.registry import RegistryAdapter


def _visible(project: models.Project):
    own = and_(models.Model.organisation_id == project.organisation_id, models.Model.project_id == project.id)
    catalogue = and_(models.Model.source == "catalogue", models.Model.organisation_id.is_(None))
    return or_(own, catalogue)


def models_query(project: models.Project, source: str | None = None) -> Select:
    q = select(models.Model).where(_visible(project))
    if source:
        q = q.where(models.Model.source == source)
    return q.order_by(models.Model.source, models.Model.name, models.Model.id)


def get_model(db: Session, project: models.Project, model_id: str) -> models.Model | None:
    return db.scalar(select(models.Model).where(models.Model.id == model_id, _visible(project)))


def versions_query(model: models.Model) -> Select:
    return select(models.ModelVersion).where(models.ModelVersion.model_id == model.id).order_by(models.ModelVersion.version.desc())


def get_version(db: Session, project: models.Project, version_id: str) -> models.ModelVersion | None:
    q = (select(models.ModelVersion).join(models.Model, models.Model.id == models.ModelVersion.model_id)
         .where(models.ModelVersion.id == version_id, _visible(project)))
    return db.scalar(q)


def latest_version(db: Session, model: models.Model) -> models.ModelVersion | None:
    return db.scalar(versions_query(model).limit(1))


def create_model(db: Session, registry: RegistryAdapter, project: models.Project, user: models.User, *, name: str,
                 source: str, base_model: str | None, description: str | None) -> models.Model:
    model = models.Model(organisation_id=project.organisation_id, project_id=project.id, name=name, source=source,
                         base_model=base_model, description=description, mlflow_name=f"{project.id}.{name}",
                         created_by=user.email)
    registry.create_model(model.mlflow_name)
    db.add(model)
    db.flush()
    return model


def register_version(db: Session, registry: RegistryAdapter, model: models.Model, user: models.User, *,
                     artifact_uri: str, kind: str, dataset_id: str | None = None, job_id: str | None = None) -> models.ModelVersion:
    """Registers a new `candidate` version. Phase 3 calls this when a training job succeeds (SPEC.md section 8, event 1)."""
    tags = {"source": model.source, "kind": kind, "project_id": model.project_id or ""}
    if job_id:
        tags["job_id"] = job_id
    if dataset_id:
        tags["dataset_id"] = dataset_id
    number = registry.register_version(model.mlflow_name, artifact_uri, tags)
    registry.set_stage(model.mlflow_name, number, "candidate")
    highest = db.scalar(select(func.max(models.ModelVersion.version)).where(models.ModelVersion.model_id == model.id)) or 0
    version = models.ModelVersion(organisation_id=model.organisation_id, project_id=model.project_id, model_id=model.id,
                                  version=highest + 1, registry_version=number, artifact_uri=artifact_uri, kind=kind, stage="candidate",
                                  dataset_id=dataset_id, job_id=job_id, created_by=user.email)
    db.add(version)
    db.flush()
    return version
