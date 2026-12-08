"""Playground (SPEC.md 6 and 13): proxies one chat request to an endpoint through the gateway and stores nothing."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import permissions as perm, schemas
from ..adapters.gateway import GatewayAdapter, GatewayError, get_gateway
from ..auth import current_user
from ..db import get_db
from ..services import lifecycle
from .endpoints import load_endpoint

router = APIRouter(prefix="/v1")


@router.post("/playground/chat")
def chat(project_id: str, body: schemas.ChatIn, user=Depends(current_user), db: Session = Depends(get_db),
         gateway: GatewayAdapter = Depends(get_gateway)):
    _, endpoint = load_endpoint(db, user, project_id, body.endpoint_id, "use")
    if not lifecycle.routes_of(db, endpoint):
        perm.deny("not_deployed", "Deploy a model version to this endpoint first", 409)
    try:
        return gateway.chat(endpoint.model_name, body.messages, {"max_tokens": body.max_tokens, "temperature": body.temperature})
    except GatewayError as e:
        perm.deny(e.code, e.message, 502 if e.status >= 500 else e.status)
