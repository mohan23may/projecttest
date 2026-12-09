"""Read-only tools the assistant plans from (docs/ASSISTANT.md, "Grounding").

Each tool calls an existing GET route's function (or an adapter's read method) with the caller's own user, so the
route's permission checks and organisation filter apply unchanged: the assistant sees what the caller can see and
nothing else. A route that refuses (no role, service not enabled, organisation admin only) leaves a data gap with its
reason instead of a number. Every result carries the API resource it came from, for the citations.

The tools never write: they run inside `readonly(db)`, which turns `commit` into `flush` and rolls everything back
when the request ends, so a GET route that tidies state on read (expired reservations, live cluster status) changes
nothing either.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core

CITATIONS = {
    "journeys": ("Project state (journeys)", "/v1/projects/{pid}/journeys", ""),
    "regions": ("Regions and GPU pools", "/v1/platform/regions", "/capacity?tab=regions"),
    "sovereignty": ("Sovereignty policies", "/v1/platform/sovereignty", "/capacity?tab=regions"),
    "capacity": ("Quotas and holdings", "/v1/platform/capacity", "/capacity?tab=quotas"),
    "reservations": ("Reservations", "/v1/platform/reservations", "/capacity?tab=quotas"),
    "catalogue": ("Catalogue shapes and SKUs", "/v1/platform/catalogue", "/usage?tab=skus"),
    "prices": ("Rate card (billing platform)", "/v1/prices", "/usage?tab=skus"),
    "usage": ("Usage over the last 30 days (metering)", "/v1/usage?project_id={pid}", "/usage"),
    "datasets": ("Datasets and their classification", "/v1/datasets?project_id={pid}", "/data?tab=datasets"),
    "clusters": ("Managed clusters", "/v1/platform/clusters?project_id={pid}", "/clusters"),
    "utilisation": ("GPU utilisation over the last 7 days", "/v1/utilisation?project_id={pid}", "/utilisation"),
    "measures": ("Fine-tune measures and insights", "/v1/workloads/fine-tuning/compare?project_id={pid}", "/fine-tune?tab=compare"),
    "estimate": ("Fine-tune estimate (rate card)", "/v1/workloads/fine-tunes/estimate?project_id={pid}", "/fine-tune?tab=new"),
    "gateway": ("Gateway latency and goodput against objectives", "/v1/gateway/analytics?project_id={pid}", "/gateway?tab=overview"),
    "policies": ("Gateway policies", "/v1/inference/policies?project_id={pid}", "/gateway?tab=keys"),
    "plan": ("Deployment planner (sizing and price)", "/v1/deployments/plan?project_id={pid}", "/deployments?tab=new"),
    "evidence": ("Sovereignty evidence", "/v1/platform/sovereignty/evidence", "/capacity?tab=regions"),
    "pipeline": ("Pipeline demand items", "/v1/projects/{pid}/capacity-demand", "/capacity?tab=pipeline"),
    "forecast": ("Capacity forecast (demand against supply)", "/v1/capacity/forecast", "/capacity?tab=forecast"),
}


@contextmanager
def readonly(db: Session):
    """Everything inside sees the session's data but cannot change it: commits become flushes, and the transaction
    is rolled back at the end."""
    commit = db.commit
    db.commit = db.flush          # type: ignore[method-assign]
    try:
        yield db
    finally:
        db.commit = commit        # type: ignore[method-assign]
        db.rollback()


def _iso_days_ago(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


class ToolBox:
    """The tools for one caller and one project. Results are cached for the request."""

    def __init__(self, db: Session, user: core.User, project: core.Project):
        self.db, self.user, self.project = db, user, project
        self.org = db.get(core.Organisation, user.organisation_id)
        self._cache: dict[str, object] = {}
        self.gaps: dict[str, str] = {}       # tool -> why there is no data
        self.used: list[str] = []            # tools whose data shaped the answer, in order
        self.recording: list[str] | None = None   # while set, the tools one step's status was read from

    # ------------------------------------------------------------------ plumbing

    def _get(self, key: str, fn):
        if key in self._cache:
            return self._cache[key]
        try:
            value = fn()
        except HTTPException as e:
            detail = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail)}
            self.gaps[key] = detail.get("message", "Not available")
            value = None
        except NotImplementedError:
            self.gaps[key] = "The system behind this data is not connected yet"
            value = None
        self._cache[key] = value
        return value

    def cite(self, key: str) -> str:
        if key not in self.used:
            self.used.append(key)
        if self.recording is not None and key not in self.recording:
            self.recording.append(key)
        return key

    def citations(self) -> list[dict]:
        out = []
        for key in self.used:
            label, resource, page = CITATIONS[key]
            out.append({"id": key, "label": label, "resource": resource.replace("{pid}", self.project.id),
                        "page": page})
        return out

    @property
    def is_admin(self) -> bool:
        return bool(self.user.is_org_admin)

    def can(self, action: str, services: list[str]) -> bool:
        from ... import permissions as perm
        return any(perm.can(self.db, self.user, self.project, action, s) for s in services) if services else True

    # ------------------------------------------------------------------ tools

    def facts(self):
        from ..guide.routes import Facts
        return self._get("journeys", lambda: Facts(self.db, self.project))

    def regions(self) -> dict | None:
        from ..platform.routes import regions
        return self._get("regions", lambda: regions(user=self.user))

    def sovereignty(self) -> dict | None:
        """The policy that applies to the project (the organisation's, else the project's), or None when unset."""
        from ..platform.routes import get_sovereignty

        def run():
            items = get_sovereignty(user=self.user, db=self.db)["items"]
            org = next((p for p in items if p["scope"] == "organisation"), None)
            mine = next((p for p in items if p["project_id"] == self.project.id), None)
            applies = org if org and org["sovereign"] else (mine or org)
            return {"applies": applies, "items": items}
        return self._get("sovereignty", run)

    def capacity(self) -> dict | None:
        from ..platform.routes import my_capacity
        return self._get("capacity", lambda: my_capacity(user=self.user, db=self.db))

    def reservations(self) -> list | None:
        from ..platform.routes import list_reservations
        r = self._get("reservations", lambda: list_reservations(user=self.user, db=self.db))
        return None if r is None else r["items"]

    def catalogue(self) -> dict | None:
        from ..platform.routes import catalogue
        return self._get("catalogue", lambda: catalogue(product=None, region=None, include_retired=False, user=self.user))

    def price(self, sku: str) -> dict | None:
        """One price from the BillingAdapter (the platform billing mock or the real billing platform)."""
        from ..platform.adapters import get_platform_billing
        book = self._cache.setdefault("prices", {})
        if sku not in book:
            try:
                p = get_platform_billing().price_for(self.user.organisation_id, sku)
                book[sku] = {"sku": sku, "unit_price": str(p.unit_price), "pricing_unit": p.pricing_unit,
                             "currency": p.currency, "contract": p.organisation_id is not None}
            except NotImplementedError:
                self.gaps["prices"] = "The billing platform is not connected yet, so no prices are shown"
                book[sku] = None
        return book[sku]

    @property
    def contract_billing(self) -> bool:
        return self.org.billing_mode == "contract"

    def usage(self) -> dict | None:
        from ...routers.usage import usage

        def run():
            rep = usage(project_id=self.project.id, start=_iso_days_ago(30), end=None, group_by="sku", user=self.user, db=self.db)
            return {"totals": rep["totals"], "currency": rep["currency"], "billing_mode": rep["billing_mode"],
                    "data_as_of": rep["data_as_of"]}
        return self._get("usage", run)

    def datasets(self) -> list | None:
        from ...routers.datasets import list_datasets
        r = self._get("datasets", lambda: list_datasets(project_id=self.project.id, limit=100, cursor=None, user=self.user, db=self.db))
        return None if r is None else r["items"]

    def clusters(self) -> list | None:
        from ..platform.routes import list_clusters
        r = self._get("clusters", lambda: list_clusters(project_id=self.project.id, include_deleted=False, user=self.user, db=self.db))
        return None if r is None else r["items"]

    def utilisation(self) -> dict | None:
        from ..fleet.routes import utilisation
        return self._get("utilisation", lambda: utilisation(project_id=self.project.id, days=7, user=self.user, db=self.db))

    def demand(self) -> list | None:
        """The project's pipeline of demand items (docs/FORECAST.md)."""
        from ..capacity.routes import list_demand
        r = self._get("pipeline", lambda: list_demand(project_id=self.project.id, user=self.user, db=self.db))
        return None if r is None else r["items"]

    def forecast(self) -> dict | None:
        """The capacity forecast (organisation admins: every project, supply and recommendations), 6 months, likely."""
        from ..capacity.routes import forecast
        return self._get("forecast", lambda: forecast(horizon=6, scenario="likely", region=None, gpu_type=None,
                                                      project_id=self.project.id, user=self.user, db=self.db))

    def measures(self) -> list | None:
        """The project's fine-tunes with their measures and insights (the compare view, without advancing any run)."""
        from ... import permissions as perm
        from ...adapters.billing import get_billing
        from ...adapters.telemetry import get_telemetry
        from ...adapters.training import get_training
        from ..workloads import finetuning as fts
        from ..workloads.tables import FineTune

        def run():
            perm.require(self.db, self.user, self.project.id, "read", "models")
            rows = list(self.db.scalars(select(FineTune).where(FineTune.organisation_id == self.user.organisation_id,
                                                               FineTune.project_id == self.project.id)
                                        .order_by(FineTune.created_at.desc(), FineTune.id).limit(20)))
            out = []
            for ft in rows:
                m = fts.measures(self.db, get_training(), get_billing(), get_telemetry(), ft)
                job = self.db.get(core.TrainingJob, ft.training_job_id)
                model = self.db.get(core.Model, job.model_id) if job and job.model_id else None
                out.append({"id": ft.id, "name": model.name if model else ft.id, "method": ft.method, "mfu": m["mfu"]["value"],
                            "goodput": m["goodput"]["value"], "cost_per_million_training_tokens": m["cost"]["per_million_training_tokens"],
                            "currency": m["cost"]["currency"],
                            "insights": [{"code": i["code"], "severity": i.get("severity", "info"), "message": i.get("message", "")}
                                         for i in m["insights"]]})
            return out
        return self._get("measures", run)

    def estimate(self, method: str, gpu_type: str, dataset_id: str, base_version_id: str) -> dict | None:
        """POST /v1/workloads/fine-tunes/estimate: sizing and cost from the rate card. It stores nothing."""
        from ...adapters.billing import get_billing
        from ..workloads.finetune_routes import estimate
        from ..workloads.schemas import EstimateIn
        key = f"estimate:{method}:{gpu_type}"

        def run():
            body = EstimateIn(base_model_version_id=base_version_id, dataset_id=dataset_id, method=method, gpu_type=gpu_type)
            e = estimate(project_id=self.project.id, body=body, user=self.user, db=self.db, billing=get_billing())
            return {"gpus": e["sizing"]["gpu_count"], "hours": e["estimate"]["hours"], "total": e["estimate"]["total"],
                    "currency": e["estimate"]["currency"], "sku": e["estimate"]["lines"][0]["sku"]}
        value = self._get(key, run)
        if key in self.gaps:
            self.gaps["estimate"] = self.gaps.pop(key)
        return value

    def gateway(self) -> dict | None:
        from ..gateway.routes import gateway_analytics
        return self._get("gateway", lambda: gateway_analytics(project_id=self.project.id, days=7, user=self.user, db=self.db))

    def project_policy(self) -> dict | None:
        from ..inference.control import list_policies

        def run():
            items = list_policies(project_id=self.project.id, user=self.user, db=self.db)["items"]
            return {"project": next((p for p in items if p["scope"] == "project"), None)}
        return self._get("policies", run)

    def catalogue_version(self, name: str) -> str | None:
        """The approved version id of a catalogue model (catalogue models are shared, not tenant data)."""
        m = self.db.scalar(select(core.Model).where(core.Model.source == "catalogue", core.Model.name == name))
        if m is None:
            return None
        v = self.db.scalar(select(core.ModelVersion).where(core.ModelVersion.model_id == m.id)
                           .order_by(core.ModelVersion.version.desc()))
        return v.id if v else None

    def own_versions(self, stages: tuple[str, ...]) -> list[dict]:
        """The project's own model versions in the given stages (needs read on models)."""
        if not self.can("read", ["models"]):
            return []
        rows = self.db.execute(select(core.Model, core.ModelVersion).join(core.ModelVersion, core.ModelVersion.model_id == core.Model.id)
                               .where(core.Model.organisation_id == self.user.organisation_id, core.Model.project_id == self.project.id,
                                      core.Model.source != "catalogue", core.ModelVersion.stage.in_(stages))
                               .order_by(core.ModelVersion.created_at.desc()))
        return [{"id": v.id, "model": m.name, "version": v.version, "stage": v.stage, "kind": v.kind} for m, v in rows]


def money(x) -> str:
    return str(Decimal(str(x)).quantize(Decimal("0.01")))
