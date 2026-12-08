"""MeteringAdapter (SPEC.md 17.6). Usage is counted by Rafay, not by the console (17.2):
compute usage comes from Rafay Usage Metering, token usage from Rafay Token Factory.

The mock plays Rafay: it reads what the mock gateway, serving and training systems recorded, and returns usage lines
split by UTC day.
"""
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
    meter: str                # gpu_seconds | input_tokens | cache_read_input_tokens | output_tokens (SPEC.md 16.6, 17.4)
    quantity: float
    unit: str                 # GPU-seconds | tokens
    sku: str
    ts_start: datetime
    ts_end: datetime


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


class MockMetering:
    def __init__(self, clock=time.time) -> None:
        self.clock = clock

    def _systems(self):
        from .gateway import get_gateway
        from .serving import get_serving
        from .training import get_training
        return get_gateway(), get_serving(), get_training()

    def compute_usage(self, org_id, start, end):
        _, serving, training = self._systems()
        s, e = start.timestamp(), end.timestamp()
        lines = []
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
