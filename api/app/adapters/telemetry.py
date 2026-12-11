"""TelemetryAdapter (programme F.6 and A1.23): per-GPU metrics as NVIDIA's DCGM exporter publishes them to Prometheus.

Metric definitions used by the fleet product (app/products/fleet). Names are dcgm-exporter 4.10.0's
(`DCGM_METRIC_SCHEME=units`, the default), checked against NVIDIA/dcgm-exporter@4.10.0 etc/default-counters.csv:

- **busy** is SM active, `DCGM_FI_PROF_SM_UTIL_RATIO` (DCGM field 1002, called `DCGM_FI_PROF_SM_ACTIVE` before 4.x;
  :156, shipped commented out and enabled by deploy/components/dcgm-exporter/values.yaml): the share of cycles in
  which a streaming multiprocessor had at least one warp resident, averaged over the GPU's SMs.
  `DCGM_FI_DEV_GPU_UTIL_RATIO` (:47) is the share of time *any* kernel ran, so one small kernel keeps it at 1.0 while
  most of the chip is idle: it overstates how busy a GPU is and is reported beside SM active, never used for "busy".
  When SM active has no samples, `DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO` (:155) is the fall-back.
- tensor active: `DCGM_FI_PROF_TENSOR_UTIL_RATIO` (:158); memory: `DCGM_FI_DEV_FB_USED_BYTES` / (used +
  `DCGM_FI_DEV_FB_FREE_BYTES`) (:76-77); power: `DCGM_FI_DEV_BOARD_POWER_WATTS` (:25); temperature:
  `DCGM_FI_DEV_GPU_TEMP_CELSIUS` (:17); Xid: `DCGM_FI_DEV_XID_ERROR` (:53) holds the value of the *last* Xid, so
  errors are counted as `changes()` of that gauge over the window.
- `classic` reads the pre-4.10 names (`DCGM_FI_DEV_GPU_UTIL` in %, `DCGM_FI_DEV_FB_USED` in MiB, ...) for older
  exporters only; with 4.10.0 it matches no series.
- Labels: `gpu` (index), `UUID`, `Hostname`, `modelName`, and `namespace`, `pod`, `container` from the exporter's
  Kubernetes pod mapping. Federated series carry `cluster` (the Rafay cluster id).

`mock` computes deterministic, plausible samples from the activity the platform itself saw (gateway token counts for
deployments and pools, running jobs, idle allocations), so the numbers react to a demo. Nothing is stored per sample.
`prometheus` reads the real series through the Prometheus HTTP API (`/api/v1/query`, `/api/v1/query_range`).
"""
import hashlib
import math
import os
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from .. import config

HOUR = 3600

# Per-GPU facts: memory (GB), board power limit and idle draw (W), DCGM modelName, and the dense BF16 Tensor Core peak
# (TFLOPS, without structured sparsity) that model FLOPs utilisation is measured against (docs/MEASUREMENTS.md). This
# is the one catalogue of these figures; app/finetuning/sizing.py and measures.py read it. Sources: NVIDIA H100 SXM5 and
# H200 SXM product briefs (700 W; BF16 1,979 TFLOPS "with sparsity", half without), HGX B200 (1,000 W per GPU; 36
# PFLOPS FP16/BF16 per 8-GPU board), L40S data sheet (350 W, 48 GB). `peak_verified` says whether the dense figure was
# checked against the vendor's own published text when it was written down.
GPU_SPECS = {
    "H100": {"memory_gb": 80, "tdp_w": 700, "idle_w": 75, "model": "NVIDIA H100 80GB HBM3", "bf16_dense_tflops": 989,
             "peak_source": "NVIDIA H100 datasheet: SXM BF16 Tensor Core 1,979 TFLOPS with sparsity, 1/2 without",
             "peak_verified": True},
    "H200": {"memory_gb": 141, "tdp_w": 700, "idle_w": 80, "model": "NVIDIA H200", "bf16_dense_tflops": 989,
             "peak_source": "NVIDIA H200 datasheet: SXM BF16 Tensor Core 1,979 TFLOPS with sparsity, 1/2 without",
             "peak_verified": True},
    "B200": {"memory_gb": 180, "tdp_w": 1000, "idle_w": 140, "model": "NVIDIA B200", "bf16_dense_tflops": 2250,
             "peak_source": "NVIDIA HGX B200: 36 PFLOPS FP16/BF16 per 8 GPUs (sparsity not labelled); 2.25 PFLOPS dense "
                            "per GPU from Lenovo Press LP2226, not from NVIDIA's own text", "peak_verified": False},
    "L40S": {"memory_gb": 48, "tdp_w": 350, "idle_w": 35, "model": "NVIDIA L40S", "bf16_dense_tflops": 181,
             "peak_source": "NVIDIA L40S data sheet, 362 TFLOPS with sparsity (from memory)", "peak_verified": False},
}
DEFAULT_SPEC = {"memory_gb": 80, "tdp_w": 700, "idle_w": 75, "model": "NVIDIA GPU", "bf16_dense_tflops": None,
                "peak_source": None, "peak_verified": False}


def spec(gpu_type: str) -> dict:
    return GPU_SPECS.get(gpu_type, DEFAULT_SPEC)


@dataclass
class GpuTarget:
    """The GPUs one resource holds. `hosts` names the servers (DCGM `Hostname`) whose GPUs it holds, with the GPU
    indices on each; `selector` is the Prometheus label match for the real adapter (label -> regular expression).
    `profile` and `load` drive the mock only: `load` maps an hour's start to the demand the platform saw in it (0..1)."""
    kind: str
    id: str
    gpu_type: str
    gpus: float
    profile: str = "seeded"              # inference | training | interactive | seeded
    load: dict[int, float] | None = None
    hosts: list[tuple[str, list[int]]] = field(default_factory=list)
    selector: dict[str, str] = field(default_factory=dict)
    xid: int = 0                         # Xid events already known for the window (health events, B.9)
    seed: str = ""                       # mock only: what the samples are hashed with instead of `id` (a run's stable key)


@dataclass
class Point:
    """Hourly average over a target's GPUs (temperature: the hottest GPU; xid: events in the hour)."""
    util: float          # DCGM_FI_DEV_GPU_UTIL_RATIO
    sm: float            # SM active: DCGM_FI_PROF_SM_UTIL_RATIO (field 1002)
    tensor: float        # DCGM_FI_PROF_TENSOR_UTIL_RATIO
    mem: float           # FB used / (used + free)
    power_w: float       # per GPU
    temp_c: float
    xid: int = 0


@dataclass
class GpuSample:
    index: int
    uuid: str
    host: str
    util_pct: float
    sm_active_pct: float
    tensor_active_pct: float
    mem_used_gb: float
    mem_total_gb: float
    power_w: float
    temp_c: float
    xid_errors: int


class TelemetryAdapter(Protocol):
    def series(self, target: GpuTarget, start: float, end: float) -> dict[int, Point]: ...   # hour start -> Point
    def gpus(self, target: GpuTarget, at: float) -> list[GpuSample]: ...
    # Time per output token of one vLLM endpoint (vllm:inter_token_latency_seconds, labels namespace and model_name as
    # the vllm-endpoint chart's PodMonitor scrapes them): {"itl_p50_ms", "itl_p95_ms"}, or None without samples.
    def token_latency(self, namespace: str, model: str, start: float, end: float) -> dict | None: ...
    # Speculative decoding of one vLLM endpoint over the window, from vLLM's counters (SPEC_METRICS):
    # {"acceptance_rate", "mean_acceptance_length", "draft_tokens", "accepted_tokens"}, or None without drafts.
    def spec_decode(self, namespace: str, model: str, start: float, end: float) -> dict | None: ...


ITL_METRIC = "vllm:inter_token_latency_seconds"
# vLLM v0.35.0 vllm/v1/spec_decode/metrics.py:200-208 (Prometheus adds _total to counters):
#   acceptance rate        = rate(accepted_tokens_total) / rate(draft_tokens_total)
#   mean acceptance length = 1 + rate(accepted_tokens_total) / rate(drafts_total)
SPEC_METRICS = {"accepted": "vllm:spec_decode_num_accepted_tokens_total",
                "draft_tokens": "vllm:spec_decode_num_draft_tokens_total",
                "drafts": "vllm:spec_decode_num_drafts_total"}


def spec_summary(accepted: float, draft_tokens: float, drafts: float) -> dict | None:
    if draft_tokens <= 0 or drafts <= 0:
        return None
    return {"acceptance_rate": round(accepted / draft_tokens, 4), "mean_acceptance_length": round(1 + accepted / drafts, 3),
            "draft_tokens": int(draft_tokens), "accepted_tokens": int(accepted)}


def _h(*parts) -> float:
    """A stable number in [0, 1) from the parts."""
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def gpu_uuid(host: str, index: int) -> str:
    d = hashlib.sha256(f"{host}/{index}".encode()).hexdigest()
    return f"GPU-{d[:8]}-{d[8:12]}-{d[12:16]}-{d[16:20]}-{d[20:32]}"


def hours(start: float, end: float) -> list[int]:
    """Starts of the UTC hours that overlap [start, end)."""
    h = int(start // HOUR * HOUR)
    out = []
    while h < end:
        out.append(h)
        h += HOUR
    return out


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


class MockTelemetry:
    """Deterministic samples. Demand per hour comes from `target.load` when the platform saw activity (tokens served,
    jobs running); otherwise from the profile: training ~0.86 SM active, interactive ~0.10, and for allocations whose
    use the platform cannot see (bare metal, instances, clusters) a level fixed per resource with a daily cycle.
    `set_profile` pins a resource's numbers (tests, demos): sm (0..1), mem (0..1), temp_add (C), xid (count)."""

    TENSOR_SHARE = {"inference": 0.55, "training": 0.70, "interactive": 0.30, "seeded": 0.45}

    def __init__(self) -> None:
        self.overrides: dict[str, dict] = {}

    def set_profile(self, resource_id: str, **values) -> None:
        self.overrides.setdefault(resource_id, {}).update(values)

    @staticmethod
    def _key(t: GpuTarget, hour: int):
        """The hour a sample is hashed with. A training job's level is its own, not the clock's: its readings are the
        same whenever the run is read or replayed (the measures of a run do not move between page loads)."""
        return "run" if t.profile == "training" and t.load is None else hour

    @staticmethod
    def _sid(t: GpuTarget) -> str:
        return t.seed or t.id

    def _demand(self, t: GpuTarget, hour: int) -> float:
        if t.load is not None:
            return t.load.get(hour, 0.0)
        if t.profile == "training":
            return 0.86 + 0.06 * (_h(self._sid(t), self._key(t, hour)) - 0.5)
        if t.profile == "interactive":
            return 0.06 + 0.08 * _h(self._sid(t), hour)
        level = 0.08 + 0.80 * _h("level", t.id)
        day = 0.80 + 0.20 * math.sin(2 * math.pi * ((hour // HOUR) % 24 - 6) / 24)
        return _clip(level * day + 0.04 * (_h(self._sid(t), hour) - 0.5))

    def _point(self, t: GpuTarget, hour: int, salt: str = "") -> Point:
        o = self.overrides.get(t.id, {})
        s = spec(t.gpu_type)
        if "sm" in o:
            sm = o["sm"]
        else:
            sm = _clip(0.01 + 0.99 * self._demand(t, hour) * (1 + 0.04 * (_h(self._sid(t), self._key(t, hour), "sm") - 0.5)))
        if salt:                                   # spread between the GPUs of one resource
            sm = _clip(sm * (1 + 0.12 * (_h(self._sid(t), self._key(t, hour), salt) - 0.5)))
        util = _clip(sm * 1.3 + 0.03) if sm > 0.02 else sm
        tensor = sm * self.TENSOR_SHARE.get(t.profile, 0.45)
        if "mem" in o:
            mem = o["mem"]
        elif t.profile == "inference":
            mem = 0.86 + 0.02 * _h(self._sid(t), "mem")    # vLLM reserves --gpu-memory-utilization (0.9) of memory up front
        elif t.profile == "training":
            mem = 0.55 + 0.30 * _h(self._sid(t), "mem")
        elif t.profile == "interactive":
            mem = 0.20 + 0.15 * _h(self._sid(t), "mem")
        else:
            mem = _clip(0.10 + 0.65 * sm)
        power = s["idle_w"] + (s["tdp_w"] - s["idle_w"]) * _clip(0.15 * util + 0.85 * sm)
        temp = 30 + 45 * power / s["tdp_w"] + o.get("temp_add", 0)
        return Point(util, sm, tensor, mem, power, temp, 0)

    def series(self, target, start, end):
        out = {h: self._point(target, h) for h in hours(start, end)}
        xid = target.xid + self.overrides.get(target.id, {}).get("xid", 0)
        if xid and out:
            out[max(out)].xid = xid                # known events, shown in the latest hour
        return out

    def token_latency(self, namespace, model, start, end):
        """A fixed inter-token latency per endpoint: p50 12 to 30 ms, p95 1.7 times that."""
        p50 = round(12 + 18 * _h("itl", namespace, model))
        return {"itl_p50_ms": p50, "itl_p95_ms": round(p50 * 1.7)}

    def spec_decode(self, namespace, model, start, end):
        """Fixed counts per endpoint: 3 draft tokens per draft, 40% to 75% of them accepted."""
        drafts = 100_000
        accepted = round(drafts * 3 * (0.40 + 0.35 * _h("spec", namespace, model)))
        return spec_summary(accepted, drafts * 3, drafts)

    def gpus(self, target, at):
        hour = int(at // HOUR * HOUR)
        s = spec(target.gpu_type)
        slots = target.hosts or [(f"{target.kind}-{target.id[:8]}", list(range(max(1, math.ceil(target.gpus)))))]
        xid = target.xid + self.overrides.get(target.id, {}).get("xid", 0)
        fraction = target.gpus if target.gpus < 1 else 1.0
        out = []
        for host, indices in slots:
            for i in indices:
                p = self._point(target, hour, salt=f"{host}/{i}")
                total = s["memory_gb"] * fraction
                out.append(GpuSample(i, gpu_uuid(host, i), host, round(p.util * 100, 1), round(p.sm * 100, 1),
                                     round(p.tensor * 100, 1), round(p.mem * total, 1), round(total, 1),
                                     round(p.power_w, 1), round(p.temp_c, 1), xid if not out else 0))
        return out


# --------------------------------------------------------------------------------------------- Prometheus (real)

# `units`: dcgm-exporter 4.10.0 (etc/default-counters.csv line numbers in the module docstring). `classic`: older
# exporters only.
METRICS = {
    "classic": {"util": "DCGM_FI_DEV_GPU_UTIL", "sm": "DCGM_FI_PROF_SM_ACTIVE", "gr": "DCGM_FI_PROF_GR_ENGINE_ACTIVE",
                "tensor": "DCGM_FI_PROF_PIPE_TENSOR_ACTIVE", "fb_used": "DCGM_FI_DEV_FB_USED",
                "fb_free": "DCGM_FI_DEV_FB_FREE", "power": "DCGM_FI_DEV_POWER_USAGE", "temp": "DCGM_FI_DEV_GPU_TEMP",
                "xid": "DCGM_FI_DEV_XID_ERRORS", "util_scale": 100.0, "fb_scale": 1024.0},       # % ; MiB per GB
    "units": {"util": "DCGM_FI_DEV_GPU_UTIL_RATIO", "sm": "DCGM_FI_PROF_SM_UTIL_RATIO", "gr": "DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO",
              "tensor": "DCGM_FI_PROF_TENSOR_UTIL_RATIO", "fb_used": "DCGM_FI_DEV_FB_USED_BYTES",
              "fb_free": "DCGM_FI_DEV_FB_FREE_BYTES", "power": "DCGM_FI_DEV_BOARD_POWER_WATTS",
              "temp": "DCGM_FI_DEV_GPU_TEMP_CELSIUS", "xid": "DCGM_FI_DEV_XID_ERROR", "util_scale": 1.0,
              "fb_scale": 1024.0 ** 3},
}


def selector(target: GpuTarget) -> str:
    """PromQL label matchers for a target: its `selector`, else its hosts by `Hostname`."""
    sel = dict(target.selector)
    if not sel and target.hosts:
        sel["Hostname"] = "|".join(re.escape(h) for h, _ in target.hosts)
    if not sel:
        raise ValueError(f"no label selector for {target.kind} {target.id}")
    return ",".join(f'{k}=~"{v}"' for k, v in sorted(sel.items()))


class PrometheusTelemetry:
    """Reads DCGM exporter series from Prometheus (or a compatible store such as Thanos or Mimir). Bearer token from
    the variable named by PROMETHEUS_TOKEN_ENV at call time; nothing is stored."""

    def __init__(self, url: str | None = None, transport: httpx.BaseTransport | None = None, scheme: str | None = None,
                 token: str | None = None) -> None:
        tok = token if token is not None else os.getenv(config.PROMETHEUS_TOKEN_ENV, "")
        headers = {"Accept": "application/json"} | ({"Authorization": f"Bearer {tok}"} if tok else {})
        self.http = httpx.Client(base_url=(url or config.PROMETHEUS_URL).rstrip("/"), transport=transport, timeout=30,
                                 headers=headers)
        self.m = METRICS[scheme or config.DCGM_METRIC_SCHEME]

    def _get(self, path: str, params: dict) -> list[dict]:
        r = self.http.get(path, params=params)
        r.raise_for_status()
        body = r.json()
        if body.get("status") != "success":
            raise RuntimeError(f"Prometheus {path}: {body.get('errorType')}: {body.get('error')}")
        return body["data"]["result"]

    def query(self, expr: str, at: float) -> list[dict]:
        return self._get("/api/v1/query", {"query": expr, "time": f"{at:.3f}"})

    def query_range(self, expr: str, start: float, end: float, step: int = HOUR) -> dict[int, float]:
        """One series' values by hour start. Prometheus evaluates at start, start+step, ...; `avg_over_time(...[1h])`
        evaluated at the end of an hour is that hour's average, so the value at t belongs to the hour t - step."""
        res = self._get("/api/v1/query_range", {"query": expr, "start": f"{start + step:.0f}", "end": f"{end:.0f}",
                                                "step": str(step)})
        out: dict[int, float] = {}
        for s in res[:1]:
            for ts, v in s.get("values", []):
                if v not in ("NaN", "+Inf", "-Inf"):
                    out[int(float(ts)) - step] = float(v)
        return out

    def series(self, target, start, end):
        sel, m = selector(target), self.m
        h0 = int(start // HOUR * HOUR)
        h1 = int(math.ceil(end / HOUR) * HOUR)
        over = lambda name, agg="avg": f"{agg}({agg}_over_time({name}{{{sel}}}[1h]))"
        sm = self.query_range(over(m["sm"]), h0, h1) or self.query_range(over(m["gr"]), h0, h1)
        util = self.query_range(over(m["util"]), h0, h1)
        tensor = self.query_range(over(m["tensor"]), h0, h1)
        mem = self.query_range(f"avg(avg_over_time({m['fb_used']}{{{sel}}}[1h]) / (avg_over_time({m['fb_used']}{{{sel}}}[1h])"
                               f" + avg_over_time({m['fb_free']}{{{sel}}}[1h])))", h0, h1)
        power = self.query_range(over(m["power"]), h0, h1)
        temp = self.query_range(f"max(max_over_time({m['temp']}{{{sel}}}[1h]))", h0, h1)
        xid = self.query_range(f"sum(changes({m['xid']}{{{sel}}}[1h]))", h0, h1)
        out = {}
        for h in hours(start, end):
            if h not in sm and h not in util:
                continue                       # no samples: the hour is not reported rather than reported as idle
            out[h] = Point(util.get(h, 0.0) / m["util_scale"], sm.get(h, 0.0), tensor.get(h, 0.0), mem.get(h, 0.0),
                           power.get(h, 0.0), temp.get(h, 0.0), int(xid.get(h, 0)))
        return out

    def gpus(self, target, at):
        sel, m = selector(target), self.m
        names = [m[k] for k in ("util", "sm", "gr", "tensor", "fb_used", "fb_free", "power", "temp")]
        rows = self.query(f'{{__name__=~"{"|".join(names)}",{sel}}}', at)
        xid = {(r["metric"].get("Hostname", ""), r["metric"].get("gpu", "")): int(float(r["value"][1]))
               for r in self.query(f"changes({m['xid']}{{{sel}}}[24h])", at)}
        by_gpu: dict[tuple, dict] = {}
        for r in rows:
            lab = r["metric"]
            key = (lab.get("Hostname", ""), lab.get("gpu", ""), lab.get("UUID", ""))
            by_gpu.setdefault(key, {})[lab["__name__"]] = float(r["value"][1])
        rev = {v: k for k, v in m.items() if isinstance(v, str)}
        out = []
        for (host, gpu, uuid), vals in sorted(by_gpu.items(), key=lambda kv: (kv[0][0], int(kv[0][1] or 0))):
            v = {rev[k]: x for k, x in vals.items()}
            used, free = v.get("fb_used", 0.0) / m["fb_scale"], v.get("fb_free", 0.0) / m["fb_scale"]
            sm = v.get("sm", v.get("gr", 0.0))
            out.append(GpuSample(int(gpu or 0), uuid, host, round(v.get("util", 0.0) / m["util_scale"] * 100, 1),
                                 round(sm * 100, 1), round(v.get("tensor", 0.0) * 100, 1), round(used, 1),
                                 round(used + free, 1), round(v.get("power", 0.0), 1), round(v.get("temp", 0.0), 1),
                                 xid.get((host, gpu), 0)))
        return out

    def token_latency(self, namespace, model, start, end):
        sel = f'namespace="{namespace}",model_name="{model}"'
        window = max(60, int(end - start))
        out = {}
        for q, key in ((0.5, "itl_p50_ms"), (0.95, "itl_p95_ms")):
            res = self.query(f"histogram_quantile({q}, sum by (le) (rate({ITL_METRIC}_bucket{{{sel}}}[{window}s])))", end)
            v = res[0]["value"][1] if res else "NaN"
            if v in ("NaN", "+Inf", "-Inf"):
                return None
            out[key] = round(float(v) * 1000)
        return out

    def spec_decode(self, namespace, model, start, end):
        sel = f'namespace="{namespace}",model_name="{model}"'
        window = max(60, int(end - start))
        v = {}
        for key, metric in SPEC_METRICS.items():
            res = self.query(f"sum(increase({metric}{{{sel}}}[{window}s]))", end)
            x = res[0]["value"][1] if res else "NaN"
            if x in ("NaN", "+Inf", "-Inf"):
                return None
            v[key] = float(x)
        return spec_summary(v["accepted"], v["draft_tokens"], v["drafts"])


_instance = None


def get_telemetry() -> TelemetryAdapter:
    global _instance
    if _instance is None:
        _instance = PrometheusTelemetry() if config.TELEMETRY_ADAPTER == "prometheus" else MockTelemetry()
    return _instance
