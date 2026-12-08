"""Bare-metal usage as the metering system reports it (programme B.8; SPEC.md 16.4, 16.6).

Registered with `adapters.metering.register_compute_source`. It reads what the mock orchestration system recorded: for
each allocation, the interval each host served it. Node-seconds count from the acceptance time (B.5, E5) and stop at
release or when break-fix swaps a host out (B.9). One line per allocation, SKU and UTC day, so an allocation's daily
line keeps its idempotency key while hosts come and go.
"""
from datetime import datetime, timezone

from ...adapters.metering import UsageLine, split_by_day
from ...adapters.orchestration import get_orchestration

DAY = 86400


def _dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def compute_source(org_id: str, s: float, e: float) -> list[UsageLine]:
    orch = get_orchestration()
    lines = []
    for a in getattr(orch, "bare_metal", {}).values():
        if a["organisation_id"] != org_id or a["accepted_at"] is None:
            continue
        now = orch.clock()
        per_day: dict[float, list] = {}       # day start -> [node-seconds, last end]
        for h in a["hosts"]:
            start, stop = max(h["start"], a["accepted_at"]), h["end"] if h["end"] is not None else now
            for x, y in split_by_day(start, stop, s, e):
                d = per_day.setdefault(x // DAY * DAY, [0.0, y])
                d[0] += y - x
                d[1] = max(d[1], y)
        for day in sorted(per_day):
            qty, y = per_day[day]
            # The line starts where billing starts that day, so its key does not move when a host is swapped later.
            first = max(a["accepted_at"], day, s)
            if qty > 0:
                lines.append(UsageLine(org_id, a["project_id"], "bare_metal", a["allocation_id"], "node_seconds", qty,
                                       "node-seconds", f"node.{a['gpu_type']}.bare_metal", _dt(first), _dt(y)))
    return lines
