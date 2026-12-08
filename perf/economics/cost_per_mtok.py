#!/usr/bin/env python3
"""P2: cost per million output tokens from measured throughput (P1) and the GPU's hourly cost (section 14.5).

    cost per million tokens = GPU cost per hour / (tokens per second per GPU x 3600 x utilisation / 1,000,000)

Utilisation is the share of the hour the GPU serves at the measured rate; P2 reports 35%, 50% and 70%. A model
passes when its cost at the planning utilisation is at or under its price floor.

Input: a JSON list (or a CSV with the same columns) of P1 results:
    {"model": "...", "gpu": "H100", "output_tokens_per_second_per_gpu": 2500,
     "gpu_cost_per_hour": 2.10, "price_floor_per_mtok": 0.60}      # price_floor_per_mtok is optional

    python perf/economics/cost_per_mtok.py p1-results.json [--utilisation 0.35 0.5 0.7] [--plan 0.5] [--json]
Exit code 1 when any model with a price floor is above it at the planning utilisation.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_UTILISATION = (0.35, 0.50, 0.70)


def tokens_per_gpu_hour(tokens_per_second: float, utilisation: float) -> float:
    if tokens_per_second < 0:
        raise ValueError("throughput cannot be negative")
    if not 0 < utilisation <= 1:
        raise ValueError("utilisation must be in (0, 1]")
    return tokens_per_second * 3600 * utilisation


def cost_per_million_tokens(gpu_cost_per_hour: float, tokens_per_second: float, utilisation: float) -> float:
    """Cost of one million tokens on a GPU costing `gpu_cost_per_hour`, serving at `tokens_per_second` for
    `utilisation` of the hour."""
    if gpu_cost_per_hour < 0:
        raise ValueError("GPU cost cannot be negative")
    tokens = tokens_per_gpu_hour(tokens_per_second, utilisation)
    if tokens == 0:
        raise ValueError("zero throughput has no cost per token")
    return gpu_cost_per_hour / (tokens / 1_000_000)


@dataclass
class Row:
    model: str
    gpu: str
    output_tokens_per_second_per_gpu: float
    gpu_cost_per_hour: float
    price_floor_per_mtok: float | None = None


def load(path: Path) -> list[Row]:
    if path.suffix == ".csv":
        with path.open() as f:
            raw = list(csv.DictReader(f))
    else:
        raw = json.loads(path.read_text())
    rows = []
    for r in raw:
        floor = r.get("price_floor_per_mtok")
        rows.append(Row(model=r["model"], gpu=r["gpu"],
                        output_tokens_per_second_per_gpu=float(r["output_tokens_per_second_per_gpu"]),
                        gpu_cost_per_hour=float(r["gpu_cost_per_hour"]),
                        price_floor_per_mtok=float(floor) if floor not in (None, "") else None))
    return rows


def report(rows: list[Row], utilisations=DEFAULT_UTILISATION, plan: float = 0.5) -> list[dict]:
    out = []
    for r in rows:
        costs = {f"{u:.0%}": round(cost_per_million_tokens(r.gpu_cost_per_hour, r.output_tokens_per_second_per_gpu, u), 4)
                 for u in utilisations}
        at_plan = cost_per_million_tokens(r.gpu_cost_per_hour, r.output_tokens_per_second_per_gpu, plan)
        passed = None if r.price_floor_per_mtok is None else at_plan <= r.price_floor_per_mtok
        out.append({"model": r.model, "gpu": r.gpu, "tokens_per_second_per_gpu": r.output_tokens_per_second_per_gpu,
                    "gpu_cost_per_hour": r.gpu_cost_per_hour, "cost_per_mtok": costs,
                    "plan_utilisation": plan, "cost_per_mtok_at_plan": round(at_plan, 4),
                    "price_floor_per_mtok": r.price_floor_per_mtok, "pass": passed})
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("results", type=Path)
    p.add_argument("--utilisation", type=float, nargs="+", default=list(DEFAULT_UTILISATION))
    p.add_argument("--plan", type=float, default=0.5, help="utilisation the price floor is checked at")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    rep = report(load(args.results), args.utilisation, args.plan)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        cols = [f"{u:.0%}" for u in args.utilisation]
        print(f"{'model':32} {'gpu':6} {'tok/s/GPU':>10} {'$/GPU-h':>8} " + " ".join(f"{c:>9}" for c in cols)
              + f" {'floor':>7} result")
        for r in rep:
            result = {True: "PASS", False: "FAIL", None: "-"}[r["pass"]]
            floor = "-" if r["price_floor_per_mtok"] is None else f"{r['price_floor_per_mtok']:.3f}"
            print(f"{r['model']:32} {r['gpu']:6} {r['tokens_per_second_per_gpu']:>10.0f} {r['gpu_cost_per_hour']:>8.2f} "
                  + " ".join(f"{r['cost_per_mtok'][c]:>9.4f}" for c in cols) + f" {floor:>7} {result}")
    return 1 if any(r["pass"] is False for r in rep) else 0


if __name__ == "__main__":
    sys.exit(main())
