"""The signed-in user and sign-out (docs/IDENTITY-AND-ROLES.md, docs/SECURITY.md).

The console reads who is signed in from `GET /v1/me` instead of keeping it in the browser: with AUTH_MODE=oidc the
browser holds only oauth2-proxy's HttpOnly session cookie. `POST /v1/auth/sign-out` writes the sign-out to the audit
log; the console then sends the browser to oauth2-proxy's sign-out URL, which clears the cookie and ends the Keycloak
session (end-session endpoint).
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import config, models
from ..auth import current_user, session_ref
from ..db import get_db

router = APIRouter(prefix="/v1", tags=["session"])


@router.get("/me")
def me(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    org = db.get(models.Organisation, user.organisation_id)
    claims = getattr(request.state, "token_claims", None) or {}
    exp = claims.get("exp")
    return {"email": user.email, "organisation": {"id": org.id, "name": org.name}, "is_org_admin": user.is_org_admin,
            "auth_mode": config.AUTH_MODE, "token_expires_at": int(exp) if isinstance(exp, (int, float)) else None}


@router.post("/auth/sign-out", status_code=204)
def sign_out(request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    claims = getattr(request.state, "token_claims", None) or {}
    db.add(models.AuditLog(organisation_id=user.organisation_id, actor=user.email, action="auth.sign_out",
                           target=session_ref(claims) or f"user:{user.id}", detail={"auth_mode": config.AUTH_MODE}))
    db.commit()
