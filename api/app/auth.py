"""Development sign-in only. Real sign-in is OIDC through Keycloak in a later phase."""
from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, models
from .db import get_db


def current_user(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> models.User:
    if config.AUTH_MODE != "mock":
        raise HTTPException(501, detail={"code": "auth_not_configured", "message": "OIDC sign-in is not built yet"})
    prefix = "Bearer dev:"
    if not authorization.startswith(prefix):
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Send Authorization: Bearer dev:<email>"})
    user = db.scalar(select(models.User).where(models.User.email == authorization[len(prefix):]))
    if user is None:
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Unknown user"})
    return user


def operator(x_operator_key: str = Header(default="")) -> None:
    if x_operator_key != config.OPERATOR_KEY:
        raise HTTPException(403, detail={"code": "operator_only", "message": "Operator key required"})
