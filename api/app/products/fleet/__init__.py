"""Fleet: GPU utilisation (A1.23, F.6 DCGM telemetry), token economics per GPU-hour (section 14.6, P2) and DCIM
(B.1: NetBox as the source of truth for sites, racks, devices and power). See docs/FLEET.md.

| Route | What it does |
|---|---|
| `GET /v1/utilisation` | a project's GPU-hours held and busy, cost and idle cost, per day and per resource, recommendations |
| `GET /v1/utilisation/tokens` | tokens per GPU-hour and cost per million tokens per deployment and serverless model |
| `GET /v1/utilisation/resources/{kind}/{id}` | one resource's GPUs now and its hourly series |
| `GET /v1/internal/fleet/utilisation`, `/tenants/{id}/utilisation`, `/token-economics` | operator fleet views |
| `/v1/internal/dcim/sites`, `racks`, `racks/{id}`, `capacity`, `alerts`, `sync`, `sync-runs` | operator DCIM |

Adapters: `app/adapters/telemetry.py` (mock, Prometheus) and `app/adapters/dcim.py` (mock, NetBox; Redfish readings).
Nothing per sample is stored; usage and billing are not changed (GPU time comes from the metering system).
"""
from . import tables  # noqa: F401  (registers the DCIM tables)
from .routes import customer, dcim, dev, dev_enabled, internal

routers = [customer, internal, dcim] + ([dev] if dev_enabled() else [])


def reset() -> None:
    from ...adapters import dcim as dc, telemetry
    telemetry._instance = None
    dc.reset()

