"""Permission check in the order of SPEC.md 15.4."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

ROLE_ACTIONS = {
    "project_admin": {"read", "use", "create", "manage"},
    "developer": {"read", "use", "create"},
    "inference_user": {"read", "use"},
    "viewer": {"read"},
}
ROLE_RANK = ["viewer", "inference_user", "developer", "project_admin"]


def deny(code: str, message: str, status: int = 403):
    raise HTTPException(status, detail={"code": code, "message": message})


def entitled_keys(db: Session, organisation_id: str) -> set[str]:
    rows = db.scalars(select(models.Entitlement.service_key).where(
        models.Entitlement.organisation_id == organisation_id, models.Entitlement.status == "active"))
    return set(rows)


def project_service_keys(db: Session, project_id: str) -> set[str]:
    return set(db.scalars(select(models.ProjectService.service_key).where(models.ProjectService.project_id == project_id)))


def get_project(db: Session, user: models.User, project_id: str) -> models.Project:
    project = db.get(models.Project, project_id)
    if project is None or project.organisation_id != user.organisation_id:
        deny("not_found", "Project not found", 404)
    return project


def bindings_for(db: Session, user: models.User, project_id: str) -> list[models.RoleBinding]:
    group_ids = set(db.scalars(select(models.GroupMember.group_id).where(models.GroupMember.user_id == user.id)))
    out = []
    for b in db.scalars(select(models.RoleBinding).where(models.RoleBinding.project_id == project_id)):
        if (b.principal_type == "user" and b.principal_id == user.id) or (b.principal_type == "group" and b.principal_id in group_ids):
            out.append(b)
    return out


def allowed_actions(db: Session, user: models.User, project: models.Project, service_key: str | None) -> set[str]:
    if user.is_org_admin:
        return {"read", "use", "create", "manage"}
    actions: set[str] = set()
    for b in bindings_for(db, user, project.id):
        if service_key is None or not b.services or service_key in b.services:
            actions |= ROLE_ACTIONS.get(b.role, set())
    return actions


def require(db: Session, user: models.User, project_id: str, action: str, service_key: str | None = None) -> models.Project:
    project = get_project(db, user, project_id)                       # 1. same organisation
    if service_key is not None:
        if service_key not in entitled_keys(db, user.organisation_id):  # 2. entitled
            deny("service_not_in_plan", f"{service_key} is not in the organisation plan")
        if service_key not in project_service_keys(db, project.id):     # 3. enabled in project
            deny("service_not_enabled", f"{service_key} is not enabled in this project")
    actions = allowed_actions(db, user, project, service_key)          # 4. role
    if not actions:
        deny("not_found", "Project not found", 404)
    if action not in actions:
        deny("role_not_allowed", f"Your role does not allow '{action}'")
    return project


def require_org_admin(user: models.User) -> None:
    if not user.is_org_admin:
        deny("role_not_allowed", "Organisation admin required")
