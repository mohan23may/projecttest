"""MeteringAdapter (SPEC.md 17.6). Usage is counted by Rafay, not by the console (17.2):
compute usage comes from Rafay Usage Metering, token usage from Rafay Token Factory.

The mock plays Rafay: it reads what the mock gateway, serving, training and orchestration systems recorded, and
returns usage lines split by UTC day. Each line carries an idempotency key (`event_id`, SPEC.md 16.6): the same
resource, meter, SKU and day always has the same key, and its quantity grows until the day ends.
"""
import hashlib
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from .. import config

DAY = 86400


@dataclass(frozen=True)
class UsageLine:
    organisation_id: str
    project_id: str
    service_key: str
    resource_id: str          # console id of the endpoint or training job
    meter: str                # node_seconds | gpu_seconds | input_tokens | cache_read_input_tokens | output_tokens (16.6, 17.4)
    quantity: float
    unit: str                 # node-seconds | GPU-seconds | tokens
    sku: str
    ts_start: datetime
    ts_end: datetime
    event_id: str = ""        # idempotency key from the metering system; derived by `event_key` when not given


def event_key(line: UsageLine) -> str:
    if line.event_id:
        return line.event_id
    raw = "|".join([line.organisation_id, line.project_id, line.resource_id, line.meter, line.sku, line.ts_start.isoformat()])
    return "ue_" + hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class UsageReport:
    lines: list[UsageLine]
    as_of: datetime           # Rafay usage can lag by up to an hour (SPEC.md 17.6)


class MeteringAdapter(Protocol):
    def compute_usage(self, org_id: str, start: datetime, end: datetime) -> UsageReport: ...
    def token_usage(self, org_id: str, start: datetime, end: datetime) -> UsageReport: ...


def _dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def split_by_day(a: float, b: float, start: float, end: float) -> list[tuple[float, float]]:
    """The parts of [a, b) inside [start, end), cut at UTC midnights."""
    a, b = max(a, start), min(b, end)
    out = []
    while a < b:
        midnight = (a // DAY + 1) * DAY
        out.append((a, min(b, midnight)))
        a = min(b, midnight)
    return out


# Usage sources added by product packages (app/products). Each is called as fn(org_id, start_ts, end_ts) and returns
# UsageLine objects, the way the real metering system would report that product's usage.
COMPUTE_SOURCES: list = []
TOKEN_SOURCES: list = []


def register_compute_source(fn) -> None:
    if fn not in COMPUTE_SOURCES:
        COMPUTE_SOURCES.append(fn)


def register_token_source(fn) -> None:
    if fn not in TOKEN_SOURCES:
        TOKEN_SOURCES.append(fn)


class MockMetering:
    def __init__(self, clock=time.time) -> None:
        self.clock = clock

    def _systems(self):
        from .gateway import get_gateway
        from .serving import get_serving
        from .training import get_training
        return get_gateway(), get_serving(), get_training()

    def compute_usage(self, org_id, start, end):
        from .orchestration import get_orchestration
        _, serving, training = self._systems()
        s, e = start.timestamp(), end.timestamp()
        lines = []
        orch = get_orchestration()
        for external_id, a in getattr(orch, "allocations", {}).items():   # bare metal: allocation time, whole nodes
            if a["organisation_id"] != org_id:
                continue
            stop = a["released_at"] or orch.clock()
            for x, y in split_by_day(a["allocated_at"], stop, s, e):
                lines.append(UsageLine(org_id, a["project_id"], "bare_metal", a["allocation_id"], "node_seconds",
                                       (y - x) * a["nodes"], "node-seconds", f"node.{a['gpu_type']}.bare_metal", _dt(x), _dt(y)))
        for ep in getattr(serving, "endpoints", {}).values():            # dedicated and batch endpoints: GPU time held
            spec = ep["spec"]
            if spec.organisation_id != org_id or spec.type == "serverless":
                continue
            stop = ep["deleted_at"] or serving.clock()
            gpus = spec.min_replicas * spec.gpus_per_replica
            for a, b in split_by_day(ep["created"], stop, s, e):
                if gpus:
                    lines.append(UsageLine(org_id, spec.project_id, "inference", spec.endpoint_id, "gpu_seconds", (b - a) * gpus,
                                           "GPU-seconds", f"gpu.{spec.gpu_type}.serving", _dt(a), _dt(b)))
        for external_id, job in getattr(training, "jobs", {}).items():   # training jobs: GPU time while running
            spec = job["spec"]
            if spec.organisation_id != org_id:
                continue
            st = training.status(external_id)
            if st.started_at is None:
                continue
            stop = st.finished_at or training.clock()
            for a, b in split_by_day(st.started_at, stop, s, e):
                lines.append(UsageLine(org_id, spec.project_id, "models", spec.job_id, "gpu_seconds", (b - a) * spec.gpu_count,
                                       "GPU-seconds", f"gpu.{spec.gpu_type}.training", _dt(a), _dt(b)))
        for source in COMPUTE_SOURCES:
            lines.extend(source(org_id, s, e))
        return UsageReport(lines, _dt(self.clock()))

    def token_usage(self, org_id, start, end):
        gateway, serving, _ = self._systems()
        types = {ep["spec"].endpoint_id: ep["spec"].type for ep in getattr(serving, "endpoints", {}).values()}
        s, e = start.timestamp(), end.timestamp()
        sums: dict[tuple, float] = defaultdict(float)
        for r in getattr(gateway, "requests", []):
            if r["organisation_id"] != org_id or not s <= r["ts"] < e:
                continue
            day = r["ts"] // DAY * DAY
            for meter in ("input_tokens", "cache_read_input_tokens", "output_tokens"):
                if r[meter]:
                    sums[(r["project_id"], r["endpoint_id"], day, meter)] += r[meter]
        lines = []
        for (project_id, endpoint_id, day, meter), qty in sorted(sums.items()):
            kind = "serverless" if types.get(endpoint_id) == "serverless" else "dedicated"
            service = "serverless" if kind == "serverless" else "inference"
            lines.append(UsageLine(org_id, project_id, service, endpoint_id, meter, qty, "tokens", f"{kind}.{meter}",
                                   _dt(max(day, s)), _dt(min(day + DAY, e))))
        for source in TOKEN_SOURCES:
            lines.extend(source(org_id, s, e))
        return UsageReport(lines, _dt(self.clock()))


class NotBuiltMetering:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay metering adapter is blocked until Rafay supplies its API reference (SPEC.md 17.7)")


_instance = None


def get_metering() -> MeteringAdapter:
    global _instance
    if _instance is None:
        _instance = MockMetering() if config.METERING_ADAPTER == "mock" else NotBuiltMetering()
    return _instance
