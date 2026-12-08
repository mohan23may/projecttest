"""Gateway traffic analytics (programme A1.3, A1.5, A1.14, A1.17): requests, tokens, latency, cache hits and refusals
per day, model, key and service tier. Read from what the gateway records per request: counts and timings only, never
a prompt or an output. In production the Token Router exports the same series."""
import math
from collections import defaultdict
from datetime import datetime, timezone


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))]


def _bucket() -> dict:
    return {"requests": 0, "errors": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "_lat": [], "_ttft": []}


def _close(b: dict) -> dict:
    prompt = b["input_tokens"] + b["cached_tokens"]
    out = {k: v for k, v in b.items() if not k.startswith("_")}
    out.update(p50_latency_ms=_pct(b["_lat"], 0.5), p95_latency_ms=_pct(b["_lat"], 0.95), p50_ttft_ms=_pct(b["_ttft"], 0.5),
               cache_hit_rate=round(b["cached_tokens"] / prompt, 4) if prompt else 0.0,
               error_rate=round(b["errors"] / (b["requests"] + b["errors"]), 4) if b["requests"] + b["errors"] else 0.0)
    return out


def summarise(records: list[dict], refusals: list[dict], names: dict[str, str], key_names: dict[str, str],
              resource: str | None = None) -> dict:
    totals, days, model, keyb, tier = _bucket(), defaultdict(_bucket), defaultdict(_bucket), defaultdict(_bucket), defaultdict(_bucket)
    codes: dict[str, int] = defaultdict(int)
    for r in records:
        if resource and r.get("resource_id") != resource:
            continue
        day = datetime.fromtimestamp(r["ts"], timezone.utc).date().isoformat()
        for b in (totals, days[day], model[r.get("model", "")], keyb[r.get("key_id", "")], tier[r.get("service_tier", "standard")]):
            b["requests"] += 1
            b["input_tokens"] += r.get("input_tokens", 0)
            b["cached_tokens"] += r.get("cache_read_input_tokens", 0)
            b["output_tokens"] += r.get("output_tokens", 0)
            if r.get("latency_ms") is not None:
                b["_lat"].append(r["latency_ms"])
                b["_ttft"].append(r["ttft_ms"])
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
