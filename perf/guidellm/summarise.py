#!/usr/bin/env python3
"""P1 / P4 / P14: summarise GuideLLM result files and check them against the target sheet (targets.yaml).

    summarise.py --targets targets.yaml --test p1 results/p1-*.json     # table; exit 1 if a P1 target is missed
    summarise.py --cache-counters http://<pod>:8000/metrics             # prints vLLM prefix-cache counters as JSON
    summarise.py --cache-hit-rate '<before json>' '<after json>'        # P4 hit rate over one run

For each benchmark (one load level) it reads output tokens per second, TTFT p95 and ITL p95. The best load level is
the highest throughput whose latency is inside the limits; that figure feeds P2 (perf/economics/cost_per_mtok.py).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

import yaml


def _get(d: dict, *path, default=None):
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d


def _dist(metrics: dict, name: str, stat: str):
    """GuideLLM reports each metric split by request status; use successful requests."""
    m = metrics.get(name, {})
    m = m.get("successful", m)
    if stat == "mean":
        return m.get("mean")
    return _get(m, "percentiles", stat)


def levels(report: dict) -> list[dict]:
    out = []
    for b in report.get("benchmarks", []):
        m = b.get("metrics", {})
        out.append({
            "rate": _get(b, "args", "strategy", "rate") or _get(b, "args", "strategy", "type_"),
            "output_tps": _dist(m, "output_tokens_per_second", "mean"),
            "ttft_p95_ms": _dist(m, "time_to_first_token_ms", "p95"),
            "itl_p95_ms": _dist(m, "inter_token_latency_ms", "p95"),
        })
    return out


def best(lvls: list[dict], ttft_limit: float, itl_limit: float) -> dict | None:
    ok = [lv for lv in lvls if lv["output_tps"] is not None and lv["ttft_p95_ms"] is not None
          and lv["ttft_p95_ms"] <= ttft_limit and (lv["itl_p95_ms"] is None or lv["itl_p95_ms"] <= itl_limit)]
    return max(ok, key=lambda lv: lv["output_tps"], default=None)


def check(files: list[Path], targets: dict) -> tuple[list[dict], bool]:
    rows, ok = [], True
    defaults = targets.get("defaults", {})
    for f in files:
        spec = {**defaults, **(targets.get("targets", {}).get(f.stem) or {})}
        b = best(levels(json.loads(f.read_text())), spec["ttft_p95_ms"], spec["itl_p95_ms"])
        target = spec.get("min_output_tps")
        passed = None if target is None else (b is not None and b["output_tps"] >= target)
        ok &= passed is not False
        rows.append({"run": f.stem, "best": b, "min_output_tps": target, "pass": passed})
    return rows, ok


CACHE_COUNTERS = ("vllm:prefix_cache_queries_total", "vllm:prefix_cache_hits_total")


def parse_counters(text: str) -> dict:
    out = dict.fromkeys(CACHE_COUNTERS, 0.0)
    for line in text.splitlines():
        m = re.match(r"^([a-z_:]+)(\{[^}]*\})?\s+([0-9.eE+-]+)$", line.strip())
        if m and m.group(1) in out:
            out[m.group(1)] += float(m.group(3))
    return out


def hit_rate(before: dict, after: dict) -> dict:
    q = after[CACHE_COUNTERS[0]] - before[CACHE_COUNTERS[0]]
    h = after[CACHE_COUNTERS[1]] - before[CACHE_COUNTERS[1]]
    return {"queried_tokens": q, "hit_tokens": h, "hit_rate": (h / q) if q else None}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--targets", type=Path)
    p.add_argument("--test")
    p.add_argument("--cache-counters", metavar="METRICS_URL")
    p.add_argument("--cache-hit-rate", nargs=2, metavar=("BEFORE", "AFTER"))
    p.add_argument("files", nargs="*", type=Path)
    a = p.parse_args(argv)
    if a.cache_counters is not None:
        text = urllib.request.urlopen(a.cache_counters, timeout=10).read().decode() if a.cache_counters else ""
        print(json.dumps(parse_counters(text)))
        return 0
    if a.cache_hit_rate:
        print(json.dumps(hit_rate(*(json.loads(x) for x in a.cache_hit_rate))))
        return 0
    targets = yaml.safe_load(a.targets.read_text()) if a.targets else {}
    rows, ok = check(a.files, targets)
    for r in rows:
        b = r["best"] or {}
        result = {True: "PASS", False: "FAIL", None: "report"}[r["pass"]]
        print(f"{r['run']:28} best output tok/s {b.get('output_tps') or 0:>10.1f} "
              f"TTFT p95 {b.get('ttft_p95_ms') or 0:>8.0f} ms  target {r['min_output_tps'] or '-'}  {result}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
