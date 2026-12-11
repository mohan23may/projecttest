"""API keys (SPEC.md 6, 15.3 and 17.2). The gateway creates and holds the secret; it is returned once and never stored here.

Project admins see and revoke every key in the project. Other members see and revoke only their own. A key can only
carry scopes whose action the creator holds (SCOPE_ACTION): the `inference` scope calls models and needs `use`, so
inference users may create inference keys for themselves. Viewers (read only) cannot create keys.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.gateway import GatewayAdapter, get_gateway
from ..auth import current_user
from ..db import get_db
from .common import MAX_LIMIT, audit, page

router = APIRouter(prefix="/v1")
SERVICES = ["inference", "serverless"]
SCOPE_ACTION = {"inference": "use"}          # the action a scope needs; a key never carries more than its creator holds
ALLOWED_SCOPES = set(SCOPE_ACTION)


def key_out(k: models.ApiKey) -> dict:
    return {"id": k.id, "name": k.name, "last_four": k.last_four, "scopes": k.scopes, "created_at": k.created_at.isoformat(),
            "created_by": k.created_by, "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None}


def _is_manager(db, user, project, services) -> bool:
    return any(perm.can(db, user, project, "manage", s) for s in services)


@router.get("/api-keys")
def list_keys(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
              user=Depends(current_user), db: Session = Depends(get_db)):
    project, readable = perm.require_any(db, user, project_id, "read", SERVICES)
    q = select(models.ApiKey).where(models.ApiKey.organisation_id == user.organisation_id, models.ApiKey.project_id == project.id)
    if not _is_manager(db, user, project, readable):
        q = q.where(models.ApiKey.created_by == user.email)
    return page(db, q.order_by(models.ApiKey.created_at.desc(), models.ApiKey.id), limit, cursor, key_out)


@router.post("/api-keys", status_code=201)
def create_key(project_id: str, body: schemas.ApiKeyIn, user=Depends(current_user), db: Session = Depends(get_db),
               gateway: GatewayAdapter = Depends(get_gateway)):
    unknown = set(body.scopes) - ALLOWED_SCOPES
    if unknown or not body.scopes:
        perm.deny("invalid_request", f"Unknown scopes: {sorted(unknown)}", 422)
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    for scope in sorted(set(body.scopes)):
        if not any(perm.can(db, user, project, SCOPE_ACTION[scope], s) for s in SERVICES):
            perm.deny("role_not_allowed", f"Your role does not allow keys with the '{scope}' scope")
    created = gateway.create_key(project.organisation_id, project.id, body.name, sorted(set(body.scopes)))
    key = models.ApiKey(organisation_id=project.organisation_id, project_id=project.id, name=body.name,
                        last_four=created.secret[-4:], scopes=sorted(set(body.scopes)), external_id=created.external_id,
                        created_by=user.email)
    db.add(key)
    db.flush()
    audit(db, user, "api_key.create", key.id, {"after": {"name": key.name, "last_four": key.last_four}})
    db.commit()
    return {**key_out(key), "secret": created.secret}   # shown once


@router.delete("/api-keys/{key_id}", status_code=204)
def revoke_key(key_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
               gateway: GatewayAdapter = Depends(get_gateway)):
    project, readable = perm.require_any(db, user, project_id, "read", SERVICES)
    key = db.scalar(select(models.ApiKey).where(models.ApiKey.id == key_id, models.ApiKey.organisation_id == user.organisation_id,
                                                models.ApiKey.project_id == project.id))
    if key is None:
        perm.deny("not_found", "API key not found", 404)
    if not _is_manager(db, user, project, readable) and key.created_by != user.email:
        perm.deny("role_not_allowed", "Only a project admin can revoke another user's key")
    if key.revoked_at is None:
        gateway.revoke_key(key.external_id)
        key.revoked_at = datetime.now(timezone.utc)
        audit(db, user, "api_key.revoke", key.id, {"before": {"revoked": False}, "after": {"revoked": True}})
        db.commit()
