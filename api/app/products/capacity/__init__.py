"""Capacity planning (docs/FORECAST.md): each project's pipeline of GPU demand, and the forecast of demand against
supply (reservations, on-demand headroom within the quota, region pools) with recommendations.

- models.py: `capacity_demand` (migration 0004).
- rule.py: the reservation rule shared with the assistant (reserve when expected use costs more on demand).
- forecast.py: baseline from the MeteringAdapter, pipeline by likelihood, P50 and P90, supply, shortfalls, recommendations.
- routes.py: /v1/projects/{id}/capacity-demand, /v1/capacity/demand and /v1/capacity/forecast.
"""
from . import models  # noqa: F401  (tables are created with the others at start-up)
from .routes import router
