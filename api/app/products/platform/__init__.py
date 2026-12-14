"""Project C: platform, and the shared foundation's tenant, catalogue and ledger parts (programme document sections 6
and 10: F.3 identity is in app/auth.py; F.4 catalogue, F.5 ledger reconciliation, C.2 to C.13 here).

- catalogue.py: the product and SKU catalogue in Git, validated at start-up, published through the SkuAdapter (F.4).
- adapters.py: ClusterAdapter, InstanceAdapter, EnclaveAdapter and the mock billing platform's extensions.
- placement.py: regions, sovereignty, tenant quotas, reservations and the allocation record (C.3, C.9, C.12).
- reconciliation.py: shadow invoices and the daily reconciliation job (F.5, C.6; tests E8, E9).
- commercial.py: commercial profiles (offer, usage tiers, token commitment), approved by a second person.
- providers.py: external inference clouds (Baseten, Fireworks AI, Together AI, any OpenAI-compatible endpoint),
  approved per customer by a second person and metered on their own SKUs.
- contract.py: the tenant order, its committed capacity and the admin's signed acceptance.
- routes.py: customer routes under /v1/platform; internal.py: operator routes under /v1/internal/platform.
"""
from . import models  # noqa: F401  (tables are created with the others at start-up)
from . import adapters, catalogue
from .commercial import internal as commercial_internal, tenant as commercial_tenant
from .contract import router as contract_router
from .internal import router as internal_router
from .providers import internal as providers_internal, tenant as providers_tenant
from .routes import router as platform_router

routers = [platform_router, contract_router, internal_router, commercial_internal, commercial_tenant,
           providers_internal, providers_tenant]

# Extra rows for the service catalogue (seed.SERVICES shape: key, name, layer, package, screens).
RESOURCE_NAMES = [(models.GpuInstance, "gpu_instance")]

SERVICES = [("confidential_ai", "Confidential AI", "Infrastructure", "ai_platform", "sharon_built")]


def reset() -> None:
    global _reconciled_day
    _reconciled_day = None
    adapters.reset()
    catalogue.reset()
    adapters.install_billing()
    from ...adapters import providers as pv
    pv.recorder.reset()
    pv._instance = None


def register_usage() -> None:
    from ...adapters.metering import register_compute_source, register_token_source
    from . import providers
    catalogue.get_catalogue()            # an invalid catalogue refuses to load: start-up fails here (F.4)
    adapters.install_billing()
    register_compute_source(adapters.compute_source)
    register_token_source(providers.token_source)


_reconciled_day = None


def reconcile(db) -> None:
    """Each pass: copy every live cluster's state from the ClusterAdapter, so other products (Slurm, jobs) see a
    cluster become ready without anyone opening the Clusters page (C.2). Once per UTC day, reconcile the previous
    day: ledger against billing, inventory and invoice (C.6, E8)."""
    global _reconciled_day
    from datetime import datetime, timezone
    from sqlalchemy import select
    from ... import models as core
    from ...adapters.metering import get_metering
    from .reconciliation import run_daily
    from .routes import refresh
    for d in db.scalars(select(models.PlatformCluster)):
        c = db.get(core.Cluster, d.cluster_id)
        if c is not None and c.status != "deleted":
            refresh(db, c, d)
    db.commit()
    today = datetime.now(timezone.utc).date()
    if _reconciled_day != today:
        run_daily(db, get_metering(), adapters.get_platform_billing())
        _reconciled_day = today
