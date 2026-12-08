"""Workspaces (A2.3): JupyterHub notebook servers with frameworks pre-installed, and idle culling. Part of the
`workspaces` service. GPU workspaces count against the project's GPU quota while they run."""
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...auth import current_user, operator
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from ...services import lifecycle
from . import schemas
from .adapters.jupyterhub import IMAGES, PROFILES, WorkspaceAdapter, get_hub
from .common import iso, load, unix_name
from .tables import Workspace, WorkspaceSettings

router = APIRouter(prefix="/v1/workloads/workspaces")
internal_router = APIRouter(prefix="/v1/internal/workloads", dependencies=[Depends(operator)])
SERVICE = "workspaces"
IMAGE_BY_KEY = {i["key"]: i for i in IMAGES}


def out(w: Workspace) -> dict:
    return {"id": w.id, "project_id": w.project_id, "name": w.name, "owner": w.owner, "profile": w.profile,
            "image": w.image, "gpus": w.gpus, "status": w.status, "url": w.url, "created_at": iso(w.created_at),
            "stopped_at": iso(w.stopped_at)}


def refresh(hub: WorkspaceAdapter, w: Workspace) -> None:
    if w.status == "stopped":
        return
    st = hub.status(w.hub_user, w.name)
    w.status, w.url = st.state, st.url
    if st.state == "stopped" and w.stopped_at is None:
        w.stopped_at = datetime.now(timezone.utc)


def _settings(db: Session, project: models.Project) -> WorkspaceSettings:
    s = db.get(WorkspaceSettings, project.id)
    if s is None:
        s = WorkspaceSettings(project_id=project.id, organisation_id=project.organisation_id, idle_cull_minutes=60)
        db.add(s)
        db.flush()
    return s


def _gpus_running(db: Session, project: models.Project, exclude_id: str) -> int:
    return sum(db.scalars(select(Workspace.gpus).where(Workspace.organisation_id == project.organisation_id,
                                                       Workspace.project_id == project.id, Workspace.status != "stopped",
                                                       Workspace.id != exclude_id)))


def _start(db: Session, hub: WorkspaceAdapter, project: models.Project, w: Workspace) -> None:
    if w.gpus and lifecycle.gpus_in_use(db, project) + _gpus_running(db, project, w.id) + w.gpus > project.gpu_quota:
        perm.deny("quota_exceeded", "The workspace needs more GPUs than the project has left")
    st = hub.start(w.hub_user, w.name, {"profile": w.profile, "image": IMAGE_BY_KEY[w.image]["image"]})
    w.status, w.url, w.stopped_at = st.state, st.url, None


@router.get("/images")
def images(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require(db, user, project_id, "read", SERVICE)
    return {"images": IMAGES, "profiles": [{"key": k, "gpus": g} for k, g in PROFILES.items()]}


@router.get("/settings")
def get_settings(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    s = _settings(db, project)
    db.commit()
    return {"idle_cull_minutes": s.idle_cull_minutes}


@router.put("/settings")
def put_settings(project_id: str, body: schemas.WorkspaceSettingsIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "manage", SERVICE)
    s = _settings(db, project)
    before = s.idle_cull_minutes
    s.idle_cull_minutes = body.idle_cull_minutes
    audit(db, user, "workspace_settings.update", project.id, {"before": {"idle_cull_minutes": before},
                                                               "after": {"idle_cull_minutes": s.idle_cull_minutes}})
    db.commit()
    return {"idle_cull_minutes": s.idle_cull_minutes}


@router.post("", status_code=201)
def create(project_id: str, body: schemas.WorkspaceIn, user=Depends(current_user), db: Session = Depends(get_db),
           hub: WorkspaceAdapter = Depends(get_hub)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    if db.scalar(select(Workspace.id).where(Workspace.organisation_id == project.organisation_id,
                                            Workspace.project_id == project.id, Workspace.name == body.name)):
        perm.deny("already_exists", "A workspace with this name exists in the project", 409)
    w = Workspace(organisation_id=project.organisation_id, project_id=project.id, name=body.name, owner=user.email,
                  hub_user=unix_name(user.email), profile=body.profile, image=body.image, gpus=PROFILES[body.profile])
    db.add(w)
    db.flush()
    _start(db, hub, project, w)
    audit(db, user, "workspace.create", w.id, {"after": {"name": w.name, "profile": w.profile, "image": w.image}})
    db.commit()
    return out(w)


@router.get("")
def list_workspaces(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                    user=Depends(current_user), db: Session = Depends(get_db), hub: WorkspaceAdapter = Depends(get_hub)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = select(Workspace).where(Workspace.organisation_id == user.organisation_id, Workspace.project_id == project.id)
    for w in db.scalars(q.where(Workspace.status != "stopped")):
        refresh(hub, w)
    db.commit()
    return page(db, q.order_by(Workspace.name, Workspace.id), limit, cursor, out)


@router.get("/{workspace_id}")
def get_workspace(workspace_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                  hub: WorkspaceAdapter = Depends(get_hub)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    w = load(db, Workspace, workspace_id, project, "Workspace")
    refresh(hub, w)
    db.commit()
    return out(w)


def _own_or_admin(db, user, project, w) -> None:
    if w.owner != user.email and "manage" not in perm.allowed_actions(db, user, project, SERVICE):
        perm.deny("role_not_allowed", "Only the owner or a project admin can change this workspace")


@router.post("/{workspace_id}/stop")
def stop(workspace_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
         hub: WorkspaceAdapter = Depends(get_hub)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    w = load(db, Workspace, workspace_id, project, "Workspace")
    _own_or_admin(db, user, project, w)
    hub.stop(w.hub_user, w.name)
    w.status, w.url, w.stopped_at = "stopped", None, datetime.now(timezone.utc)
    audit(db, user, "workspace.stop", w.id)
    db.commit()
    return out(w)


@router.post("/{workspace_id}/start")
def start(workspace_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
          hub: WorkspaceAdapter = Depends(get_hub)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    w = load(db, Workspace, workspace_id, project, "Workspace")
    _own_or_admin(db, user, project, w)
    refresh(hub, w)
    if w.status != "stopped":
        perm.deny("already_running", f"Workspace is {w.status}", 409)
    _start(db, hub, project, w)
    audit(db, user, "workspace.start", w.id)
    db.commit()
    return out(w)


def cull(db: Session, hub: WorkspaceAdapter, now: float | None = None) -> list[str]:
    """Stops every running workspace idle for longer than its project's `idle_cull_minutes`, as jupyterhub-idle-culler
    does. Returns the ids stopped."""
    now = now if now is not None else getattr(hub, "clock", time.time)()
    stopped = []
    for w in db.scalars(select(Workspace).where(Workspace.status != "stopped")):
        s = db.get(WorkspaceSettings, w.project_id)
        minutes = s.idle_cull_minutes if s is not None else 60
        st = hub.status(w.hub_user, w.name)
        if minutes and st.state == "running" and st.last_activity is not None and now - st.last_activity > minutes * 60:
            hub.stop(w.hub_user, w.name)
            w.status, w.url, w.stopped_at = "stopped", None, datetime.now(timezone.utc)
            db.add(models.AuditLog(organisation_id=w.organisation_id, actor="idle-culler", action="workspace.cull",
                                   target=w.id, detail={"idle_cull_minutes": minutes}))
            stopped.append(w.id)
    db.commit()
    return stopped


@internal_router.post("/workspaces/cull")
def run_cull(db: Session = Depends(get_db), hub: WorkspaceAdapter = Depends(get_hub)):
    """Operator route: run the idle culler now (a scheduler calls it in production)."""
    return {"stopped": cull(db, hub)}
