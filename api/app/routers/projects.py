"""Projects, services, clusters, groups and role bindings (SPEC.md 15.2 and 15.6)."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.orchestration import OrchestrationAdapter, get_orchestration
from ..auth import current_user
from ..db import get_db
from ..services import capacity, lifecycle

router = APIRouter(prefix="/v1")


def _audit(db, user, action, target, detail=None):
    db.add(models.AuditLog(organisation_id=user.organisation_id, actor=user.email, action=action, target=target, detail=detail))


def _project_out(db: Session, p: models.Project) -> dict:
    clusters = db.execute(select(models.Cluster.id, models.Cluster.name, models.ProjectCluster.namespace)
                          .join(models.ProjectCluster, models.ProjectCluster.cluster_id == models.Cluster.id)
                          .where(models.ProjectCluster.project_id == p.id)).all()
    return {"id": p.id, "name": p.name, "environment": p.environment, "status": p.status, "gpu_quota": p.gpu_quota,
            "monthly_budget": p.monthly_budget, "services": sorted(perm.project_service_keys(db, p.id)),
            "clusters": [{"id": c.id, "name": c.name, "namespace": c.namespace} for c in clusters]}


def _free_quota(db: Session, org: models.Organisation, exclude_project_id: str | None = None) -> int:
    q = select(func.coalesce(func.sum(models.Project.gpu_quota), 0)).where(models.Project.organisation_id == org.id)
    if exclude_project_id:
        q = q.where(models.Project.id != exclude_project_id)
    return org.gpu_quota_total - db.scalar(q)


@router.get("/organisation")
def organisation(user=Depends(current_user), db: Session = Depends(get_db)):
    org = db.get(models.Organisation, user.organisation_id)
    return {"id": org.id, "name": org.name, "billing_mode": org.billing_mode,
            "gpu_quota_total": org.gpu_quota_total, "gpu_quota_free": _free_quota(db, org), "is_org_admin": user.is_org_admin}


@router.get("/organisation/entitlements")
def entitlements(user=Depends(current_user), db: Session = Depends(get_db)):
    entitled = perm.entitled_keys(db, user.organisation_id)
    return [{"key": s.key, "name": s.name, "layer": s.layer, "package": s.package, "screens": s.screens,
             "entitled": s.key in entitled} for s in db.scalars(select(models.Service).order_by(models.Service.layer, models.Service.name))]


@router.get("/projects")
def list_projects(user=Depends(current_user), db: Session = Depends(get_db)):
    out = []
    for p in db.scalars(select(models.Project).where(models.Project.organisation_id == user.organisation_id).order_by(models.Project.name)):
        if user.is_org_admin or perm.bindings_for(db, user, p.id):
            out.append(_project_out(db, p))
    return out


@router.post("/projects", status_code=201)
def create_project(body: schemas.ProjectIn, user=Depends(current_user), db: Session = Depends(get_db),
                   orch: OrchestrationAdapter = Depends(get_orchestration)):
    perm.require_org_admin(user)                                                        # step 1
    org = db.get(models.Organisation, user.organisation_id)
    not_entitled = set(body.services) - perm.entitled_keys(db, org.id)                  # step 2
    if not_entitled:
        perm.deny("service_not_in_plan", f"Not in the organisation plan: {sorted(not_entitled)}")
    if body.cluster_id and body.new_cluster:
        perm.deny("invalid_request", "Give cluster_id or new_cluster, not both", 422)
    project = db.scalar(select(models.Project).where(models.Project.organisation_id == org.id, models.Project.name == body.name))
    if project is not None and project.status == "active":
        perm.deny("already_exists", "A project with this name exists", 409)
    if body.gpu_quota > _free_quota(db, org, project.id if project else None):          # step 3
        perm.deny("quota_exceeded", "GPU quota is more than the organisation has free")
    if project is None:                                                                 # step 4 (retry reuses the row)
        project = models.Project(organisation_id=org.id, name=body.name, environment=body.environment,
                                 gpu_quota=body.gpu_quota, monthly_budget=body.monthly_budget)
        db.add(project)
        db.commit()
    project.rafay_project_id = orch.create_project(org.rafay_org_id or org.id, body.name)
    cluster = None                                                                      # step 5
    if body.cluster_id:
        cluster = db.get(models.Cluster, body.cluster_id)
        if cluster is None or cluster.organisation_id != org.id:
            perm.deny("not_found", "Cluster not found", 404)
    elif body.new_cluster:
        nc = body.new_cluster
        cluster = db.scalar(select(models.Cluster).where(models.Cluster.organisation_id == org.id, models.Cluster.name == nc.name))
        if cluster is None:
            cluster = models.Cluster(organisation_id=org.id, name=nc.name, type=nc.type, gpu_type=nc.gpu_type, gpu_count=nc.gpu_count)
            db.add(cluster)
            db.flush()
        cluster.rafay_cluster_id = orch.create_cluster(org.rafay_org_id or org.id, nc.name, nc.type, nc.gpu_type, nc.gpu_count)
    if cluster is not None and db.get(models.ProjectCluster, (project.id, cluster.id)) is None:
        orch.attach_cluster(project.rafay_project_id, cluster.rafay_cluster_id or cluster.id, body.name)
        db.add(models.ProjectCluster(project_id=project.id, cluster_id=cluster.id, namespace=body.name))
    for key in body.services:                                                           # step 6
        if db.get(models.ProjectService, (project.id, key)) is None:
            db.add(models.ProjectService(project_id=project.id, service_key=key))
    orch.publish_skus(project.rafay_project_id, body.services)
    orch.set_quota(project.rafay_project_id, body.gpu_quota)                            # step 7
    existing = {(b.principal_type, b.principal_id, b.role) for b in
                db.scalars(select(models.RoleBinding).where(models.RoleBinding.project_id == project.id))}
    for g in body.grants:                                                               # step 8
        _check_principal(db, org.id, g)
        if (g.principal_type, g.principal_id, g.role) not in existing:
            db.add(models.RoleBinding(project_id=project.id, **g.model_dump()))
            orch.bind_group(project.rafay_project_id, g.principal_id, g.role)
    project.status = "active"                                                           # step 9
    _audit(db, user, "project.create", project.id, {"name": body.name})
    db.commit()
    return _project_out(db, project)


def _check_principal(db: Session, org_id: str, g: schemas.GrantIn) -> None:
    model = models.Group if g.principal_type == "group" else models.User
    obj = db.get(model, g.principal_id)
    if obj is None or obj.organisation_id != org_id:
        perm.deny("not_found", f"{g.principal_type} not found", 404)


def _settings_out(st: models.ProjectSettings) -> dict:
    return {"require_eval_gate": st.require_eval_gate, "auto_approve": st.auto_approve,
            "default_eval_suite": st.default_eval_suite, "max_regression": st.max_regression}


@router.get("/projects/{project_id}")
def get_project(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read")
    settings = lifecycle.settings_for(db, project)
    db.commit()
    return {**_project_out(db, project), "settings": _settings_out(settings)}


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: schemas.ProjectPatch, user=Depends(current_user), db: Session = Depends(get_db)):
    """Lifecycle settings: `require_eval_gate`, `auto_approve`, `default_eval_suite` (`none` clears it), `max_regression`.
    Project admins and organisation admins only."""
    project = perm.require(db, user, project_id, "manage")
    settings = lifecycle.settings_for(db, project)
    before = _settings_out(settings)
    changes = body.model_dump(exclude_none=True)
    if changes.get("default_eval_suite") == "none":
        changes["default_eval_suite"] = None
    for key, value in changes.items():
        setattr(settings, key, value)
    _audit(db, user, "project.settings", project.id, {"before": before, "after": _settings_out(settings)})
    db.commit()
    return {**_project_out(db, project), "settings": _settings_out(settings)}


@router.patch("/projects/{project_id}/quota")
def set_project_quota(project_id: str, body: schemas.ProjectQuotaIn, user=Depends(current_user), db: Session = Depends(get_db),
                      orch: OrchestrationAdapter = Depends(get_orchestration)):
    """Change a project's GPU quota (docs/CAPACITY-LEDGER.md). Organisation admins only. The new quota must fit what the
    organisation has unallocated plus the project's current quota, and must not fall below what the project holds now
    (the capacity ledger) or its Kueue queue quota. Recorded with the OrchestrationAdapter and in the audit log."""
    perm.require_org_admin(user)
    project = perm.require(db, user, project_id, "read")              # same tenant (404 otherwise)
    org = db.get(models.Organisation, user.organisation_id)
    free = _free_quota(db, org, exclude_project_id=project.id)
    if body.gpu_quota > free:
        perm.deny("quota_exceeded", f"The organisation has {free} GPUs to allocate to this project")
    held = capacity.project_ledger(db, project).in_use
    if body.gpu_quota < held:
        perm.deny("quota_below_use", f"The project holds {held:g} GPUs now; release some before lowering its quota", 409)
    from ..products.workloads.tables import QueueSettings
    queue = db.scalar(select(QueueSettings).where(QueueSettings.organisation_id == org.id, QueueSettings.project_id == project.id))
    if queue is not None and body.gpu_quota < queue.gpu_quota:
        perm.deny("quota_below_queue", f"The project's Kueue queue has {queue.gpu_quota} GPUs; lower it first", 409)
    before = project.gpu_quota
    if body.gpu_quota != before:
        orch.set_quota(project.rafay_project_id or project.id, body.gpu_quota)
        project.gpu_quota = body.gpu_quota
        _audit(db, user, "project.quota", project.id, {"before": {"gpu_quota": before}, "after": {"gpu_quota": body.gpu_quota},
                                                      "held": held})
    db.commit()
    return {**_project_out(db, project), "gpu_quota_free": _free_quota(db, org), "in_use": capacity.project_ledger(db, project).out()}


@router.put("/projects/{project_id}/services")
def set_services(project_id: str, body: schemas.ServicesIn, user=Depends(current_user), db: Session = Depends(get_db),
                 orch: OrchestrationAdapter = Depends(get_orchestration)):
    project = perm.require(db, user, project_id, "manage")
    not_entitled = set(body.services) - perm.entitled_keys(db, user.organisation_id)
    if not_entitled:
        perm.deny("service_not_in_plan", f"Not in the organisation plan: {sorted(not_entitled)}")
    for ps in db.scalars(select(models.ProjectService).where(models.ProjectService.project_id == project.id)):
        db.delete(ps)
    db.flush()
    for key in set(body.services):
        db.add(models.ProjectService(project_id=project.id, service_key=key))
    orch.publish_skus(project.rafay_project_id or project.id, body.services)
    _audit(db, user, "project.services", project.id, {"services": sorted(set(body.services))})
    db.commit()
    return _project_out(db, project)


@router.get("/clusters")
def list_clusters(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(models.Cluster).where(models.Cluster.organisation_id == user.organisation_id).order_by(models.Cluster.name))
    return [{"id": c.id, "name": c.name, "type": c.type, "gpu_type": c.gpu_type, "gpu_count": c.gpu_count, "status": c.status} for c in rows]


@router.get("/groups")
def list_groups(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(models.Group).where(models.Group.organisation_id == user.organisation_id).order_by(models.Group.name))
    return [{"id": g.id, "name": g.name} for g in rows]


@router.post("/groups", status_code=201)
def create_group(body: schemas.GroupIn, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_org_admin(user)
    group = models.Group(organisation_id=user.organisation_id, name=body.name)
    db.add(group)
    db.flush()
    for email in body.member_emails:
        member = db.scalar(select(models.User).where(models.User.email == email, models.User.organisation_id == user.organisation_id))
        if member is None:
            perm.deny("not_found", f"User not found: {email}", 404)
        db.add(models.GroupMember(group_id=group.id, user_id=member.id))
    db.commit()
    return {"id": group.id, "name": group.name}


@router.get("/projects/{project_id}/role-bindings")
def list_bindings(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require(db, user, project_id, "manage")
    rows = db.scalars(select(models.RoleBinding).where(models.RoleBinding.project_id == project_id))
    return [{"id": b.id, "principal_type": b.principal_type, "principal_id": b.principal_id, "role": b.role, "services": b.services} for b in rows]


@router.post("/projects/{project_id}/role-bindings", status_code=201)
def add_binding(project_id: str, body: schemas.GrantIn, user=Depends(current_user), db: Session = Depends(get_db),
                orch: OrchestrationAdapter = Depends(get_orchestration)):
    project = perm.require(db, user, project_id, "manage")
    _check_principal(db, user.organisation_id, body)
    binding = models.RoleBinding(project_id=project.id, **body.model_dump())
    db.add(binding)
    orch.bind_group(project.rafay_project_id or project.id, body.principal_id, body.role)
    _audit(db, user, "access.grant", project.id, body.model_dump())
    db.commit()
    return {"id": binding.id}


@router.delete("/projects/{project_id}/role-bindings/{binding_id}", status_code=204)
def remove_binding(project_id: str, binding_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                   orch: OrchestrationAdapter = Depends(get_orchestration)):
    project = perm.require(db, user, project_id, "manage")
    binding = db.get(models.RoleBinding, binding_id)
    if binding is None or binding.project_id != project.id:
        perm.deny("not_found", "Binding not found", 404)
    orch.unbind_group(project.rafay_project_id or project.id, binding.principal_id, binding.role)
    db.delete(binding)
    _audit(db, user, "access.revoke", project.id, {"binding": binding_id})
    db.commit()


@router.get("/me/access")
def my_access(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """What the console menu is built from (SPEC.md 15.4)."""
    project = perm.get_project(db, user, project_id)
    if not user.is_org_admin and not perm.bindings_for(db, user, project.id):
        perm.deny("not_found", "Project not found", 404)
    entitled = perm.entitled_keys(db, user.organisation_id)
    enabled = perm.project_service_keys(db, project.id)
    services = []
    for s in db.scalars(select(models.Service).order_by(models.Service.layer, models.Service.name)):
        if s.key not in entitled:
            state, actions = "not_in_plan", []
        elif s.key not in enabled and s.package != "included":
            state, actions = "not_enabled", []
        else:
            actions = sorted(perm.allowed_actions(db, user, project, s.key))
            state = "allowed" if actions else "no_access"
        services.append({"key": s.key, "name": s.name, "layer": s.layer, "screens": s.screens, "state": state, "actions": actions})
    return {"project_id": project.id, "is_org_admin": user.is_org_admin, "services": services}
