"""Gateway traffic analytics (programme A1.3, A1.5, A1.14, A1.17): requests, tokens, latency, cache hits and refusals
per day, model, key and service tier. Read from what the gateway records per request: counts and timings only, never
a prompt or an output. In production the Token Router exports the same series.

Latency measures (docs/MEASUREMENTS.md), named after the vLLM request metrics they correspond to:

- time to first token (TTFT, `vllm:time_to_first_token_seconds`): p50 and p95.
- inter-token latency (ITL, `vllm:inter_token_latency_seconds`): the gap between consecutive output tokens, over every
  gap of every request in the bucket, from the gateway's per-request gap histogram, interpolated within a bucket the
  way Prometheus' histogram_quantile does.
- time per output token (TPOT, `vllm:request_time_per_output_token_seconds`): per request, (end-to-end - TTFT) /
  (output tokens - 1); p50 and p95 over requests.
- end-to-end latency (`vllm:e2e_request_latency_seconds`): p50_latency_ms and p95_latency_ms.
- output tokens per second per request: output tokens / end-to-end seconds, p50.
- goodput: the share of requests (refusals included) that met the service-level objective in force for them: TTFT
  at or under its target and, for requests with two or more output tokens, TPOT at or under the ITL target.
"""
import math
from collections import defaultdict
from datetime import datetime, timezone

from ...adapters.gateway_dataplane import ITL_BUCKETS_MS

# The default service-level objective: the P1 limits in perf/guidellm/targets.yaml (placeholder figures until the first
# staging run replaces them). A project, a service tier or a key can set its own.
DEFAULT_SLO = {"ttft_ms": 2000, "itl_ms": 100}


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))]


def hist_quantile(q: float, counts: list[int]) -> float | None:
    """The q-quantile of a histogram over ITL_BUCKETS_MS (plus overflow), linear within a bucket, floored to 0.1 ms."""
    total = sum(counts)
    if not total:
        return None
    rank = q * total
    cum = 0
    for i, c in enumerate(counts):
        if c and cum + c >= rank:
            if i == len(ITL_BUCKETS_MS):
                return float(ITL_BUCKETS_MS[-1])
            lo = 0 if i == 0 else ITL_BUCKETS_MS[i - 1]
            hi = ITL_BUCKETS_MS[i]
            return math.floor((lo + (hi - lo) * (rank - cum) / c) * 10) / 10
        cum += c
    return float(ITL_BUCKETS_MS[-1])


def _bucket() -> dict:
    return {"requests": 0, "errors": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "slo_met": 0, "_lat": [],
            "_ttft": [], "_tpot": [], "_otps": [], "_hist": [0] * (len(ITL_BUCKETS_MS) + 1)}


def _ms(us: int | None) -> float | None:
    return None if us is None else us / 1000


def _close(b: dict) -> dict:
    prompt = b["input_tokens"] + b["cached_tokens"]
    out = {k: v for k, v in b.items() if not k.startswith("_")}
    n = b["requests"] + b["errors"]
    out.update(p50_latency_ms=_pct(b["_lat"], 0.5), p95_latency_ms=_pct(b["_lat"], 0.95), p50_ttft_ms=_pct(b["_ttft"], 0.5),
               p95_ttft_ms=_pct(b["_ttft"], 0.95), p50_itl_ms=hist_quantile(0.5, b["_hist"]), p95_itl_ms=hist_quantile(0.95, b["_hist"]),
               p50_tpot_ms=_ms(_pct(b["_tpot"], 0.5)), p95_tpot_ms=_ms(_pct(b["_tpot"], 0.95)),
               p50_output_tps=_pct(b["_otps"], 0.5) / 10 if b["_otps"] else None,
               goodput=round(b["slo_met"] / n, 4) if n else None,
               cache_hit_rate=round(b["cached_tokens"] / prompt, 4) if prompt else 0.0,
               error_rate=round(b["errors"] / n, 4) if n else 0.0)
    return out


def meets(r: dict, slo: dict) -> bool:
    if r.get("ttft_ms") is None or r["ttft_ms"] > slo["ttft_ms"]:
        return False
    return r.get("tpot_us") is None or r["tpot_us"] <= slo["itl_ms"] * 1000


def summarise(records: list[dict], refusals: list[dict], names: dict[str, str], key_names: dict[str, str],
              resource: str | None = None, slo_for=None) -> dict:
    """`slo_for(record)` gives the objective a request is judged by (key, then tier, then project, then DEFAULT_SLO)."""
    slo_for = slo_for or (lambda r: DEFAULT_SLO)
    totals, days, model, keyb, tier = _bucket(), defaultdict(_bucket), defaultdict(_bucket), defaultdict(_bucket), defaultdict(_bucket)
    codes: dict[str, int] = defaultdict(int)
    for r in records:
        if resource and r.get("resource_id") != resource:
            continue
        day = datetime.fromtimestamp(r["ts"], timezone.utc).date().isoformat()
        met = meets(r, slo_for(r))
        for b in (totals, days[day], model[r.get("model", "")], keyb[r.get("key_id", "")], tier[r.get("service_tier", "standard")]):
            b["requests"] += 1
            b["input_tokens"] += r.get("input_tokens", 0)
            b["cached_tokens"] += r.get("cache_read_input_tokens", 0)
            b["output_tokens"] += r.get("output_tokens", 0)
            b["slo_met"] += met
            if r.get("latency_ms") is not None:
                b["_lat"].append(r["latency_ms"])
                b["_ttft"].append(r["ttft_ms"])
                if r.get("output_tokens") and r["latency_ms"] > 0:
                    b["_otps"].append(r["output_tokens"] * 10000 // r["latency_ms"])      # tenths of a token per second
            if r.get("tpot_us") is not None:
                b["_tpot"].append(r["tpot_us"])
            for i, c in enumerate(r.get("itl_hist") or []):
                b["_hist"][i] += c
    if resource is None:
        for e in refusals:
            day = datetime.fromtimestamp(e["ts"], timezone.utc).date().isoformat()
            for b in (totals, days[day], model[e.get("model", "")], keyb[e.get("key_id", "")]):
                b["errors"] += 1
            codes[e["code"]] += 1
    return {
        "totals": _close(totals),
        "by_day": [{"day": d, **_close(b)} for d, b in sorted(days.items())],
        "by_model": sorted(({"model": m, **_close(b)} for m, b in model.items()), key=lambda x: -x["requests"]),
        "by_key": sorted(({"key_id": k, "key": key_names.get(k, "unknown key"), **_close(b)} for k, b in keyb.items()),
                         key=lambda x: -x["requests"]),
        "by_tier": [{"tier": t, **_close(b)} for t, b in sorted(tier.items())],
        "errors_by_code": sorted(({"code": c, "count": n} for c, n in codes.items()), key=lambda x: -x["count"]),
    }
