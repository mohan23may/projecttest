"""Bare metal as a service (programme section 9, work packages B.1 to B.10; tests E5, E12, E13).

- B.1 inventory: adapters/inventory.py (mock, NetBox REST), service.sync_inventory
- B.2 lifecycle: statemachine.py, adapters/lifecycle.py (mock, Redfish; NICo and Base Command Manager not built)
- B.3 tenant isolation: adapters/network.py (mock fabric; BlueField, Cisco, UFM not built), service.isolation_check
- B.4 images, B.5 acceptance (signing.py), B.6 sanitisation, B.7 self-service, B.9 break-fix, B.10 migration: service.py
- B.8 metering: metering.py, registered as a compute usage source

The `bare_metal` service key is already in the catalogue (app/seed.py), so SERVICES is empty.
"""
from ...adapters.metering import register_compute_source
from . import models  # noqa: F401  (tables)
from .routes import customer, internal

routers = [customer, internal]


def reset() -> None:
    from .adapters import inventory, lifecycle, network, validation
    inventory._instance = lifecycle._instance = network._instance = None
    validation.reset()


def register_usage() -> None:
    from .metering import compute_source
    register_compute_source(compute_source)


def reconcile(db) -> None:
    """Each reconciler pass: sync the inventory and move new hosts through the lifecycle (B.1, B.2)."""
    from .service import reconcile_fleet
    reconcile_fleet(db)
