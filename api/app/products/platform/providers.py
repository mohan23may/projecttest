"""External inference clouds: the operator connects Baseten, Fireworks AI, Together AI or any OpenAI-compatible
endpoint (another neocloud, or a private or VPC deployment), and approves, per customer, who may call it.

- The operator adds a connection: the kind, a short name (`slug`), the name of the secret that holds the provider's API
  key (`key_ref`, never the key), and the models customers may call, each under an alias.
- One person requests a customer's access (a grant); a different person approves it. Requests to these models leave the
  operator's GPUs, so the approval is per customer and can be revoked at any time.
- The customer's keys then call `ext/<slug>/<alias>` through the same gateway base URL (chat, Responses and Anthropic
  Messages formats). The gateway's guardrails and the customer's approved plan still apply.
- Token counts come from the provider's `usage` and are metered on their own SKUs, `external.<kind>.<meter>`, priced in
  the billing platform. Prompts and replies are not stored.
"""
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core, permissions as perm
from ...adapters import providers as pv
from ...adapters.gateway import GatewayError
from ...adapters.metering import DAY, UsageLine
from ...auth import Operator, current_user, operator
from ...db import get_db
from . import models as pm

internal = APIRouter(prefix="/v1/internal/providers", dependencies=[Depends(operator)], tags=["external inference"])
tenant = APIRouter(prefix="/v1/providers", tags=["external inference"])

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
ALIAS = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
PREFIX = "ext/"
METERS = ("input_tokens", "cache_read_input_tokens", "output_tokens")
NOTICE = ("Requests to these models leave the operator's GPUs: the prompt and the reply pass through {label}, "
          "under that provider's terms and region. Nothing is stored by AI Cloud.")


class ModelIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    alias: str

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if any(c.isspace() for c in v):
            raise ValueError("A provider model id has no spaces")
        return v

    @field_validator("alias")
    @classmethod
    def _alias(cls, v: str) -> str:
        if not ALIAS.match(v):
            raise ValueError("alias: lower-case letters, digits, dot, dash or underscore, up to 64")
        return v


def _check_models(v: list[ModelIn]) -> list[ModelIn]:
    aliases = [m.alias for m in v]
    if len(set(aliases)) != len(aliases):
        raise ValueError("Each alias is used once")
    return v


class ConnectionIn(BaseModel):
    kind: str
    slug: str
    name: str = Field(default="", max_length=80)
    base_url: str | None = Field(default=None, max_length=300)
    key_ref: str
    region_note: str = Field(default="", max_length=200)
    models: list[ModelIn] = Field(min_length=1, max_length=100)

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in pv.KINDS:
            raise ValueError(f"kind must be one of {list(pv.KINDS)}")
        return v

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not SLUG.match(v):
            raise ValueError("slug: 2 to 31 lower-case letters, digits or dashes")
        return v

    @field_validator("key_ref")
    @classmethod
    def _key_ref(cls, v: str) -> str:
        if not pv.KEY_REF.match(v):
            raise ValueError("key_ref names an environment variable PROVIDER_KEY_<NAME> (capitals, digits, _); "
                             "it holds the key, which is never sent here")
        return v

    @field_validator("models")
    @classmethod
    def _models(cls, v: list[ModelIn]) -> list[ModelIn]:
        return _check_models(v)

    @model_validator(mode="after")
    def _base_url(self):
        if self.kind == "openai_compatible":
            u = urlsplit(self.base_url or "")
            if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
                raise ValueError("base_url: an https URL with no credentials, query or fragment, e.g. https://host/v1")
        elif self.base_url:
            raise ValueError(f"{self.kind} has a fixed base URL; leave base_url out")
        return self


class ConnectionPatch(BaseModel):
    enabled: bool | None = None
    region_note: str | None = Field(default=None, max_length=200)
    models: list[ModelIn] | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("models")
    @classmethod
    def _models(cls, v: list[ModelIn] | None) -> list[ModelIn] | None:
        return v if v is None else _check_models(v)


class GrantIn(BaseModel):
    organisation_id: str
    note: str = Field(default="", max_length=500)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _conn_dict(c: pm.ProviderConnection) -> dict:
    return {"id": c.id, "slug": c.slug, "kind": c.kind, "name": c.name, "base_url": c.base_url, "key_ref": c.key_ref,
            "models": c.models, "enabled": bool(c.enabled)}


def _conn_out(c: pm.ProviderConnection, grants: list[dict] | None = None) -> dict:
    out = {**_conn_dict(c), "label": pv.KINDS[c.kind]["label"], "effective_base_url": pv.base_url(_conn_dict(c)),
           "region_note": c.region_note, "key_present": bool(os.environ.get(c.key_ref)),
           "created_by": c.created_by, "created_at": c.created_at.isoformat(),
           "callable_models": [f"{PREFIX}{c.slug}/{m['alias']}" for m in c.models]}
    if grants is not None:
        out["grants"] = grants
    return out


def _grant_out(g: pm.ProviderGrant, org_name: str) -> dict:
    return {"id": g.id, "organisation_id": g.organisation_id, "organisation_name": org_name, "connection_id": g.connection_id,
            "status": g.status, "requested_by": g.requested_by, "requested_at": g.requested_at.isoformat(),
            "approved_by": g.approved_by, "approved_at": g.approved_at.isoformat() if g.approved_at else None, "note": g.note}


def _conn(db: Session, conn_id: str) -> pm.ProviderConnection:
    c = db.get(pm.ProviderConnection, conn_id)
    if c is None:
        perm.deny("not_found", "Connection not found", 404)
    return c


def _audit(db: Session, org_id: str | None, op: Operator, action: str, target: str, detail: dict) -> None:
    """Grants are written to the customer's audit log. Connection changes name no customer: every operator request is
    already in operator_audit_log (app/auth.py)."""
    if org_id is None:
        return
    db.add(core.AuditLog(organisation_id=org_id, actor=op.actor, action=action, target=target, detail=detail))


@internal.get("")
def list_connections(db: Session = Depends(get_db)):
    names = {o.id: o.name for o in db.scalars(select(core.Organisation))}
    grants: dict[str, list[dict]] = {}
    for g in db.scalars(select(pm.ProviderGrant).order_by(pm.ProviderGrant.requested_at)):
        grants.setdefault(g.connection_id, []).append(_grant_out(g, names.get(g.organisation_id, "")))
    conns = db.scalars(select(pm.ProviderConnection).order_by(pm.ProviderConnection.slug)).all()
    return {"kinds": [{"key": k, "label": v["label"], "base_url": v["base_url"]} for k, v in pv.KINDS.items()],
            "adapter": "http" if isinstance(pv.get_providers(), pv.HttpProviders) else "mock",
            "items": [_conn_out(c, grants.get(c.id, [])) for c in conns]}


@internal.post("", status_code=201)
def add_connection(body: ConnectionIn, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    if db.scalar(select(pm.ProviderConnection).where(pm.ProviderConnection.slug == body.slug)) is not None:
        perm.deny("conflict", f"A connection named {body.slug} exists", 409)
    c = pm.ProviderConnection(slug=body.slug, kind=body.kind, name=body.name or pv.KINDS[body.kind]["label"],
                              base_url=body.base_url, key_ref=body.key_ref, region_note=body.region_note,
                              models=[m.model_dump() for m in body.models], enabled=True, created_by=op.actor)
    db.add(c)
    db.flush()
    _audit(db, None, op, "provider_connection.added", f"provider_connection/{c.id}",
           {"kind": c.kind, "slug": c.slug, "models": len(c.models)})
    db.commit()
    return _conn_out(c, [])


@internal.patch("/{conn_id}")
def update_connection(conn_id: str, body: ConnectionPatch, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    c = _conn(db, conn_id)
    if body.enabled is not None:
        c.enabled = body.enabled
    if body.region_note is not None:
        c.region_note = body.region_note
    if body.models is not None:
        c.models = [m.model_dump() for m in body.models]
    _audit(db, None, op, "provider_connection.updated", f"provider_connection/{c.id}", body.model_dump(exclude_none=True))
    db.commit()
    return _conn_out(c)


@internal.post("/{conn_id}/check")
def check_connection(conn_id: str, db: Session = Depends(get_db)):
    """Calls the provider's /models with the connection's key: proves the URL and the key are right."""
    c = _conn(db, conn_id)
    res = pv.get_providers().check(_conn_dict(c))
    listed = set(res["models_listed"])
    return {**res, "models": [{**m, "listed_by_provider": m["id"] in listed if res["ok"] and listed else None}
                              for m in c.models]}


@internal.post("/{conn_id}/grants", status_code=201)
def request_grant(conn_id: str, body: GrantIn, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    c = _conn(db, conn_id)
    org = db.get(core.Organisation, body.organisation_id)
    if org is None:
        perm.deny("not_found", "Organisation not found", 404)
    g = db.scalar(select(pm.ProviderGrant).where(pm.ProviderGrant.organisation_id == org.id,
                                                 pm.ProviderGrant.connection_id == c.id))
    if g is not None and g.status in ("pending", "approved"):
        perm.deny("conflict", f"{org.name} already has a {g.status} grant for {c.slug}", 409)
    if g is None:
        g = pm.ProviderGrant(organisation_id=org.id, connection_id=c.id, requested_by=op.actor)
        db.add(g)
    g.status, g.requested_by, g.requested_at, g.approved_by, g.approved_at, g.note = \
        "pending", op.actor, _now(), None, None, body.note
    db.flush()
    _audit(db, org.id, op, "provider_grant.requested", f"provider_grant/{g.id}", {"connection": c.slug})
    db.commit()
    return _grant_out(g, org.name)


def _grant(db: Session, grant_id: str) -> pm.ProviderGrant:
    g = db.get(pm.ProviderGrant, grant_id)
    if g is None:
        perm.deny("not_found", "Grant not found", 404)
    return g


@internal.post("/grants/{grant_id}/approve")
def approve_grant(grant_id: str, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    g = _grant(db, grant_id)
    if g.status != "pending":
        perm.deny("conflict", "Nothing is waiting for approval", 409)
    if g.requested_by == op.actor:
        perm.deny("same_person", "A different person must approve the access they did not request", 409)
    g.status, g.approved_by, g.approved_at = "approved", op.actor, _now()
    _audit(db, g.organisation_id, op, "provider_grant.approved", f"provider_grant/{g.id}", {"connection_id": g.connection_id})
    db.commit()
    return _grant_out(g, db.get(core.Organisation, g.organisation_id).name)


@internal.post("/grants/{grant_id}/revoke")
def revoke_grant(grant_id: str, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    """Refuses a pending request or ends an approved grant; the customer's next call is refused."""
    g = _grant(db, grant_id)
    if g.status == "revoked":
        perm.deny("conflict", "Already revoked", 409)
    g.status = "revoked"
    _audit(db, g.organisation_id, op, "provider_grant.revoked", f"provider_grant/{g.id}", {"connection_id": g.connection_id})
    db.commit()
    return _grant_out(g, db.get(core.Organisation, g.organisation_id).name)


def _approved(db: Session, organisation_id: str) -> list[pm.ProviderConnection]:
    return list(db.scalars(select(pm.ProviderConnection).join(
        pm.ProviderGrant, pm.ProviderGrant.connection_id == pm.ProviderConnection.id).where(
        pm.ProviderGrant.organisation_id == organisation_id, pm.ProviderGrant.status == "approved")
        .order_by(pm.ProviderConnection.slug)))


def models_for(db: Session, organisation_id: str) -> list[dict]:
    items = []
    for c in _approved(db, organisation_id):
        label = pv.KINDS[c.kind]["label"]
        for m in c.models:
            items.append({"model": f"{PREFIX}{c.slug}/{m['alias']}", "provider": label, "connection": c.name,
                          "enabled": bool(c.enabled), "region_note": c.region_note})
    return items


@tenant.get("/models")
def my_models(project_id: str = Query(...), user=Depends(current_user), db: Session = Depends(get_db)):
    """The external models this customer's organisation is approved to call, with where requests go."""
    project = perm.get_project(db, user, project_id)
    items = models_for(db, project.organisation_id)
    labels = sorted({i["provider"] for i in items})
    return {"items": items, "notice": NOTICE.format(label=", ".join(labels)) if labels else None}


def is_external(model: str) -> bool:
    return model.startswith(PREFIX)


def resolve(db: Session, organisation_id: str, model: str) -> tuple[dict, str]:
    """(connection, the provider's model id) for `ext/<slug>/<alias>`, or the gateway error the caller sees."""
    _, _, rest = model.partition(PREFIX)
    slug, _, alias = rest.partition("/")
    c = db.scalar(select(pm.ProviderConnection).where(pm.ProviderConnection.slug == slug))
    m = next((x for x in (c.models if c else []) if x["alias"] == alias), None)
    if m is None:
        raise GatewayError(404, "model_not_found", f"The model {model} does not exist")
    g = db.scalar(select(pm.ProviderGrant).where(pm.ProviderGrant.organisation_id == organisation_id,
                                                 pm.ProviderGrant.connection_id == c.id))
    if g is None or g.status != "approved":
        raise GatewayError(403, "provider_not_approved",
                           f"Your organisation is not approved to call {pv.KINDS[c.kind]['label']}; ask your account team")
    if not c.enabled:
        raise GatewayError(503, "model_unavailable", f"The connection {slug} is switched off")
    return _conn_dict(c), m["id"]


def infer(db: Session, caller, req, clock) -> dict:
    """Send one chat request to the provider and return it in the gateway's result shape."""
    if req.kind != "chat":
        raise GatewayError(400, "unsupported_parameter", "External models are offered for chat requests only")
    if req.service_tier != "standard":
        raise GatewayError(400, "invalid_service_tier", "External models are served at the provider's standard tier")
    if (req.sampling.get("n") or 1) != 1 or req.sampling.get("logprobs"):
        raise GatewayError(400, "unsupported_parameter", "External models take n=1 and no logprobs")
    if any(m.get("images") for m in req.messages):
        raise GatewayError(400, "unsupported_parameter", "Images are not sent to external models")
    conn, provider_model = resolve(db, caller.organisation_id, req.model)
    try:
        data = pv.get_providers().chat(conn, provider_model, pv.request_body(provider_model, req))
        reply = pv.parse_reply(data)
    except pv.ProviderError as e:
        raise GatewayError(e.status, e.code, e.message) from e
    ts = clock()
    pv.recorder.add(ts=ts, organisation_id=caller.organisation_id, project_id=caller.project_id,
                    key_id=caller.key["external_id"], connection_id=conn["id"], kind=conn["kind"], model=req.model,
                    **{m: reply[m] for m in METERS})
    return {"id": f"ext{pv.recorder.seq:010d}", "created": int(ts), "model": req.model, "served_model": provider_model,
            "kind": "chat", "tool_parser": "hermes", "reasoning_parser": None, "service_tier": "standard",
            "pool": "external", "resource_id": conn["id"], "route": None, "embeddings": None, "scores": None,
            "reasoning": None, "logprobs": None, "provider": pv.KINDS[conn["kind"]]["label"], **reply}


def token_source(org_id: str, start: float, end: float) -> list[UsageLine]:
    """Metering for external calls: one line per project, connection, UTC day and meter, on external.<kind>.<meter>."""
    import hashlib
    from collections import defaultdict
    sums: dict[tuple, float] = defaultdict(float)
    for r in pv.recorder.records:
        if r["organisation_id"] != org_id or not start <= r["ts"] < end:
            continue
        day = r["ts"] // DAY * DAY
        for meter in METERS:
            if r[meter]:
                sums[(r["project_id"], r["connection_id"], r["kind"], day, meter)] += r[meter]
    out = []
    for (project, conn, kind, day, meter), qty in sorted(sums.items()):
        sku = f"external.{kind}.{meter}"
        a, b = max(day, start), min(day + DAY, end)
        eid = "ue_" + hashlib.sha256("|".join(["external", org_id, project, conn, sku, str(day)]).encode()).hexdigest()[:32]
        out.append(UsageLine(org_id, project, "external_inference", conn, meter, qty, "tokens", sku,
                             datetime.fromtimestamp(a, timezone.utc), datetime.fromtimestamp(b, timezone.utc), eid))
    return out
