"""Commercial profiles: what each customer has bought, as the gateway enforces it.

The commercial team defines a customer's offer, the usage tiers it may call (batch, background, standard,
priority) and its monthly token commitment on the operator's Commercial page. A change is proposed by one person and
approved by a different person; until then the last approved profile stays in force. The gateway reads only the
approved profile. An organisation with no approved profile keeps every tier open, as before this feature, and the
Commercial page lists it as "not set" so every account is set before go-live.

Prices are not set here: discounts and rate cards belong to the billing platform (SPEC.md 17.2).
Usage on the page comes from the MeteringAdapter; the console counts no tokens itself.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core, permissions as perm
from ...adapters.metering import MeteringAdapter, get_metering
from ...auth import Operator, current_user, operator
from ...db import get_db
from . import models as pm

TIERS = ("batch", "background", "standard", "priority")
OFFERS = {
    "self_serve": "Self-serve: pay as you go on shared capacity",
    "growth": "Growth: committed monthly tokens, shared capacity",
    "enterprise": "Enterprise: commitment, priority and reserved throughput",
    "sovereign": "Sovereign: enterprise terms in a sovereign region",
}
METERS = ("input_tokens", "cache_read_input_tokens", "output_tokens")

internal = APIRouter(prefix="/v1/internal/commercial", dependencies=[Depends(operator)], tags=["commercial"])
tenant = APIRouter(prefix="/v1/commercial", tags=["commercial"])


class ProfileIn(BaseModel):
    offer: str
    allowed_tiers: list[str] = Field(min_length=1)
    monthly_token_commit_millions: int = Field(default=0, ge=0, le=10_000_000)
    billing_plan_ref: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=500)

    @field_validator("offer")
    @classmethod
    def _offer(cls, v: str) -> str:
        if v not in OFFERS:
            raise ValueError(f"offer must be one of {list(OFFERS)}")
        return v

    @field_validator("allowed_tiers")
    @classmethod
    def _tiers(cls, v: list[str]) -> list[str]:
        bad = [t for t in v if t not in TIERS]
        if bad:
            raise ValueError(f"Unknown tiers {bad}; use {list(TIERS)}")
        if "standard" not in v:
            raise ValueError("Every profile includes the standard tier")
        return [t for t in TIERS if t in v]


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=500)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def approved_tiers(db: Session, organisation_id: str) -> tuple[str, ...] | None:
    """The tiers the gateway lets this organisation call; None when no profile has been approved (all open)."""
    p = db.get(pm.CommercialProfile, organisation_id)
    return tuple(p.approved["allowed_tiers"]) if p is not None and p.approved else None


def _out(org: core.Organisation, p: pm.CommercialProfile | None, usage: dict | None = None) -> dict:
    status = "not_set"
    if p is not None:
        status = "pending_approval" if p.pending else ("approved" if p.approved else "not_set")
    return {"organisation_id": org.id, "organisation_name": org.name, "billing_mode": org.billing_mode,
            "status": status, "version": p.version if p else 0,
            "approved": p.approved if p else None, "approved_by": p.approved_by if p else None,
            "approved_at": p.approved_at.isoformat() if p and p.approved_at else None,
            "pending": p.pending if p else None, "requested_by": p.requested_by if p else None,
            "requested_at": p.requested_at.isoformat() if p and p.requested_at else None,
            "history": (p.history or [])[-10:] if p else [], **({"usage": usage} if usage is not None else {})}


def _usage(meter: MeteringAdapter, org_id: str) -> dict:
    """Month-to-date tokens from the MeteringAdapter (Rafay Token Factory in production)."""
    end = _now()
    start = end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    try:
        report = meter.token_usage(org_id, start, end + timedelta(seconds=1))
    except Exception:   # a metering outage must not hide the commercial terms
        return {"available": False}
    totals = {m: 0.0 for m in METERS}
    for line in report.lines:
        if line.meter in totals:
            totals[line.meter] += line.quantity
    return {"available": True, "month_start": start.isoformat(), "as_of": report.as_of.isoformat(),
            **{m: int(v) for m, v in totals.items()}, "total_tokens": int(sum(totals.values()))}


def _org(db: Session, org_id: str) -> core.Organisation:
    org = db.get(core.Organisation, org_id)
    if org is None:
        perm.deny("not_found", "Organisation not found", 404)
    return org


def _audit(db: Session, org_id: str, op: Operator, action: str, detail: dict) -> None:
    db.add(core.AuditLog(organisation_id=org_id, actor=op.actor, action=action, target=f"commercial_profile/{org_id}",
                         detail=detail))


@internal.get("/accounts")
def list_accounts(db: Session = Depends(get_db), meter: MeteringAdapter = Depends(get_metering)):
    orgs = db.scalars(select(core.Organisation).order_by(core.Organisation.name)).all()
    profiles = {p.organisation_id: p for p in db.scalars(select(pm.CommercialProfile))}
    return {"offers": [{"key": k, "label": v} for k, v in OFFERS.items()], "tiers": list(TIERS),
            "items": [_out(o, profiles.get(o.id), _usage(meter, o.id)) for o in orgs]}


@internal.get("/accounts/{org_id}")
def get_account(org_id: str, db: Session = Depends(get_db), meter: MeteringAdapter = Depends(get_metering)):
    org = _org(db, org_id)
    return _out(org, db.get(pm.CommercialProfile, org_id), _usage(meter, org_id))


@internal.put("/accounts/{org_id}")
def propose(org_id: str, body: ProfileIn, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    """Propose a profile. It takes effect only when a different person approves it."""
    org = _org(db, org_id)
    p = db.get(pm.CommercialProfile, org_id)
    if p is None:
        p = pm.CommercialProfile(organisation_id=org_id, version=0, history=[])
        db.add(p)
    p.pending, p.requested_by, p.requested_at = body.model_dump(), op.actor, _now()
    p.history = [*(p.history or []), {"at": p.requested_at.isoformat(), "by": op.actor, "action": "proposed",
                                      "profile": body.model_dump()}]
    _audit(db, org_id, op, "commercial_profile.proposed", {"offer": body.offer, "allowed_tiers": body.allowed_tiers})
    db.commit()
    return _out(org, p)


@internal.post("/accounts/{org_id}/approve")
def approve(org_id: str, body: DecisionIn | None = None, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    org = _org(db, org_id)
    p = db.get(pm.CommercialProfile, org_id)
    if p is None or not p.pending:
        perm.deny("conflict", "Nothing is waiting for approval", 409)
    if p.requested_by == op.actor:
        perm.deny("same_person", "A different person must approve the change they did not propose", 409)
    p.approved, p.approved_by, p.approved_at = p.pending, op.actor, _now()
    p.pending, p.version = None, p.version + 1
    p.history = [*(p.history or []), {"at": p.approved_at.isoformat(), "by": op.actor, "action": "approved",
                                      "version": p.version, "note": (body.note if body else "")}]
    _audit(db, org_id, op, "commercial_profile.approved", {"version": p.version, "allowed_tiers": p.approved["allowed_tiers"]})
    db.commit()
    return _out(org, p)


@internal.post("/accounts/{org_id}/reject")
def reject(org_id: str, body: DecisionIn | None = None, db: Session = Depends(get_db), op: Operator = Depends(operator)):
    org = _org(db, org_id)
    p = db.get(pm.CommercialProfile, org_id)
    if p is None or not p.pending:
        perm.deny("conflict", "Nothing is waiting for approval", 409)
    p.pending = None
    p.history = [*(p.history or []), {"at": _now().isoformat(), "by": op.actor, "action": "rejected",
                                      "note": (body.note if body else "")}]
    _audit(db, org_id, op, "commercial_profile.rejected", {})
    db.commit()
    return _out(org, p)


@tenant.get("/profile")
def my_profile(project_id: str = Query(...), user=Depends(current_user), db: Session = Depends(get_db)):
    """The customer's own approved profile, read-only: which tiers its keys may call."""
    project = perm.get_project(db, user, project_id)
    p = db.get(pm.CommercialProfile, project.organisation_id)
    approved = p.approved if p is not None else None
    return {"status": "approved" if approved else "not_set", "version": p.version if p else 0,
            "offer": approved["offer"] if approved else None,
            "offer_label": OFFERS.get(approved["offer"]) if approved else None,
            "allowed_tiers": approved["allowed_tiers"] if approved else list(TIERS),
            "monthly_token_commit_millions": approved["monthly_token_commit_millions"] if approved else 0,
            "change_pending": bool(p and p.pending)}
