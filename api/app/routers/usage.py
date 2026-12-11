"""Usage and cost (SPEC.md 6, 16.8, 17.4 and 17.5, phase 5).

With `project_id`, anyone with a role on the project sees that project. Without it, an organisation admin sees every
project. Organisations billed on contract see usage without amounts.
"""
import csv
import io
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm
from ..auth import current_user
from ..db import get_db
from ..services import usage as svc

router = APIRouter(prefix="/v1")
MAX_DAYS = 366


def _utc(t: datetime) -> datetime:
    return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _window(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    """Defaults to the current month so far."""
    end = _utc(end) if end else datetime.now(timezone.utc)
    start = _utc(start) if start else end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start >= end:
        perm.deny("invalid_request", "`from` must be before `to`", 422)
    if end - start > timedelta(days=MAX_DAYS):
        perm.deny("invalid_request", f"The window is at most {MAX_DAYS} days", 422)
    return start, end


def _scope(db: Session, user: models.User, project_id: str | None) -> set[str]:
    if project_id:
        perm.require(db, user, project_id, "read")
        return {project_id}
    perm.require_org_admin(user)
    return set(db.scalars(select(models.Project.id).where(models.Project.organisation_id == user.organisation_id)))


def _report(db, user, project_id, start, end):
    projects = _scope(db, user, project_id)
    start, end = _window(start, end)
    org = db.get(models.Organisation, user.organisation_id)
    return svc.report(db, org, projects, start, end), org


@router.get("/usage")
def usage(project_id: str | None = None, start: datetime | None = Query(default=None, alias="from"),
          end: datetime | None = Query(default=None, alias="to"),
          group_by: str = Query(default="sku", pattern="^(sku|service|resource|day|project|meter)$"),
          user=Depends(current_user), db: Session = Depends(get_db)):
    rep, _ = _report(db, user, project_id, start, end)
    return {**rep, "group_by": group_by, "groups": svc.group(rep["lines"], group_by)}


@router.get("/usage/export")
def export(project_id: str | None = None, start: datetime | None = Query(default=None, alias="from"),
           end: datetime | None = Query(default=None, alias="to"), format: str = Query(default="csv", pattern="^(csv|focus)$"),
           user=Depends(current_user), db: Session = Depends(get_db)):
    """`csv`: one row per usage line. `focus`: FinOps FOCUS columns, one row per SKU, project and day (SPEC.md 17.4)."""
    rep, org = _report(db, user, project_id, start, end)
    if format == "focus":
        rows = svc.focus_rows(rep, org)
        columns = list(rows[0]) if rows else ["BillingAccountId", "SubAccountId", "ServiceCategory", "SkuId", "ConsumedQuantity",
                                              "ConsumedUnit", "PricingQuantity", "PricingUnit", "ListCost", "BilledCost",
                                              "ChargePeriodStart", "ChargePeriodEnd"]
    else:
        rows = rep["lines"]
        columns = ["day", "project", "service_key", "resource_kind", "resource_name", "meter", "quantity", "unit", "sku",
                   "pricing_quantity", "pricing_unit", "unit_price", "amount"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    headers = {"Content-Disposition": f'attachment; filename="usage-{format}.csv"', "X-Data-As-Of": rep["data_as_of"] or ""}
    if format == "focus":
        headers["X-FOCUS-Version"] = svc.FOCUS_VERSION
    return Response(buf.getvalue(), media_type="text/csv", headers=headers)


@router.get("/prices")
def prices(user=Depends(current_user), db: Session = Depends(get_db)):
    """The rate card from the billing platform, as last synced (prices come only from the BillingAdapter). It follows
    the billing mode: contract customers see none (SPEC.md 17.5). It follows the role: organisation admins and members
    who can create billable resources (`create` in some project of their organisation) see it; inference users and
    viewers, who cannot spend, do not (403)."""
    org = db.get(models.Organisation, user.organisation_id)
    if not user.is_org_admin:
        projects = db.scalars(select(models.Project).where(models.Project.organisation_id == org.id))
        if not any("create" in perm.allowed_actions(db, user, p, None) for p in projects):
            perm.deny("role_not_allowed", "Prices are shown to organisation admins and members who can create resources")
    return svc.rate_card(db, org)
