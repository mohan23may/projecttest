"""Product packages for the platform build programme (SPEC.md section 18).

Each sub-package of `app.products` is one product area (bare metal, platform, inference, AI workloads, ...). It is
found automatically, so adding a product needs no edit to shared files. A product package may define:

- `router` or `routers`: FastAPI routers, mounted by `register_all`.
- `SERVICES`: extra rows for the service catalogue, in the shape of `seed.SERVICES`.
- `reset()`: clears the product's adapter singletons; tests call `reset_all()` before each test.
- `RESOURCE_NAMES`: (table, kind) pairs; the usage view names usage lines whose resource id is a row of that table
  (the row's `name`, else the start of its id). Each table has `id` and `organisation_id` columns.
- `reconcile(db)`: periodic work, run by the reconciler worker on each pass (`reconcile_all`).
- `register_usage()`: called once at start-up to add usage sources to the mock metering system
  (`adapters.metering.register_compute_source` / `register_token_source`).

Its tables subclass `app.db.Base` in its own module and are created with the others at start-up.
"""
import importlib
import pkgutil


def packages() -> list:
    return [importlib.import_module(f"{__name__}.{m.name}") for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name)
            if m.ispkg]


def register_all(app) -> None:
    for p in packages():
        for r in [getattr(p, "router", None), *getattr(p, "routers", [])]:
            if r is not None:
                app.include_router(r)
        if hasattr(p, "register_usage"):
            p.register_usage()


def services() -> list[tuple]:
    return [s for p in packages() for s in getattr(p, "SERVICES", [])]


def resource_tables() -> list[tuple]:
    return [t for p in packages() for t in getattr(p, "RESOURCE_NAMES", [])]


def reconcile_all(db) -> None:
    for p in packages():
        if hasattr(p, "reconcile"):
            p.reconcile(db)


def reset_all() -> None:
    for p in packages():
        if hasattr(p, "reset"):
            p.reset()
