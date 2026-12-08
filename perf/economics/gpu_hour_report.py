#!/usr/bin/env python3
"""A1.23: tokens and revenue per GPU-hour (section 14.6 arithmetic) and the weekly utilisation report.

Section 14.6: revenue per GPU-hour from token sales = throughput x utilisation x price.
    tokens per GPU-hour  = tokens per second at full load x throughput multiplier x 3600 x utilisation
    revenue per GPU-hour = tokens per GPU-hour / 1,000,000 x blended price per million tokens

`scenarios` reproduces the section 14.6 table (2,500 tokens/s per GPU, US$0.60 per million tokens). `weekly` reads
measured weekly totals per GPU pool and compares token revenue per GPU-hour with the hourly rental price the same GPU
earns, which decides whether a pool should serve tokens or be rented (section 14.6, second bullet).

    python perf/economics/gpu_hour_report.py scenarios [--tps 2500] [--price 0.60]
    python perf/economics/gpu_hour_report.py weekly usage.csv
usage.csv columns: week, pool, gpu_hours_available, gpu_hours_serving, tokens, token_revenue, rental_price_per_gpu_hour
Token counts and revenue come from the usage ledger and the billing platform (never counted here).
"""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from pathlib import Path

# Section 14.6 cases: (name, utilisation, throughput multiplier).
SECTION_14_6_CASES = [
    ("Baseline: self-managed, untuned", 0.35, 1.0),
    ("Utilisation raised by shared pools, tiers and batch", 0.70, 1.0),
    ("Plus engine tuning at the low end of the claim", 0.70, 1.2),
    ("Plus engine tuning at the high end of the claim", 0.70, 1.5),
]


def tokens_per_gpu_hour(tokens_per_second: float, utilisation: float, multiplier: float = 1.0) -> float:
    if tokens_per_second < 0 or multiplier < 0:
        raise ValueError("throughput and multiplier cannot be negative")
    if not 0 <= utilisation <= 1:
        raise ValueError("utilisation must be between 0 and 1")
    return tokens_per_second * multiplier * 3600 * utilisation


def revenue_per_gpu_hour(tokens_per_hour: float, price_per_mtok: float) -> float:
    if price_per_mtok < 0:
        raise ValueError("price cannot be negative")
    return tokens_per_hour / 1_000_000 * price_per_mtok


def scenarios(tps: float = 2500, price: float = 0.60, cases=SECTION_14_6_CASES) -> list[dict]:
    out = []
    for name, util, mult in cases:
        tokens = tokens_per_gpu_hour(tps, util, mult)
        out.append({"case": name, "utilisation": util, "throughput": mult, "tokens_per_gpu_hour": tokens,
                    "revenue_per_gpu_hour": revenue_per_gpu_hour(tokens, price)})
    return out


@dataclass
class WeekRow:
    week: str
    pool: str
    gpu_hours_available: float
    gpu_hours_serving: float
    tokens: float
    token_revenue: float
    rental_price_per_gpu_hour: float


def load_weekly(path: Path) -> list[WeekRow]:
    with path.open() as f:
        return [WeekRow(r["week"], r["pool"], float(r["gpu_hours_available"]), float(r["gpu_hours_serving"]),
                        float(r["tokens"]), float(r["token_revenue"]), float(r["rental_price_per_gpu_hour"]))
                for r in csv.DictReader(f)]


def weekly(rows: list[WeekRow], target_utilisation: float = 0.70) -> list[dict]:
    out = []
    for r in rows:
        if r.gpu_hours_available <= 0:
            raise ValueError(f"{r.week} {r.pool}: no GPU-hours available")
        util = r.gpu_hours_serving / r.gpu_hours_available
        rev = r.token_revenue / r.gpu_hours_available
        out.append({
            "week": r.week, "pool": r.pool, "utilisation": round(util, 4),
            "tokens_per_gpu_hour": round(r.tokens / r.gpu_hours_available),
            "revenue_per_gpu_hour": round(rev, 4),
            "rental_price_per_gpu_hour": r.rental_price_per_gpu_hour,
            "utilisation_vs_target": round(util - target_utilisation, 4),
            # A pool moves to whichever earns more per GPU-hour (section 14.6).
            "better_use": "tokens" if rev >= r.rental_price_per_gpu_hour else "rent",
        })
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scenarios")
    s.add_argument("--tps", type=float, default=2500, help="tokens per second per GPU at full load (from P1)")
    s.add_argument("--price", type=float, default=0.60, help="blended price, US$ per million tokens")
    w = sub.add_parser("weekly")
    w.add_argument("csv", type=Path)
    w.add_argument("--target", type=float, default=0.70, help="target utilisation")
    args = p.parse_args(argv)
    if args.cmd == "scenarios":
        print(f"{'case':55} {'util':>5} {'thru':>5} {'tokens/GPU-h':>13} {'US$/GPU-h':>10}")
        for r in scenarios(args.tps, args.price):
            print(f"{r['case']:55} {r['utilisation']:>5.0%} {r['throughput']:>4.1f}x "
                  f"{r['tokens_per_gpu_hour'] / 1e6:>11.2f} M {r['revenue_per_gpu_hour']:>10.2f}")
    else:
        print(f"{'week':10} {'pool':10} {'util':>6} {'vs target':>9} {'tokens/GPU-h':>13} {'US$/GPU-h':>10} "
              f"{'rental':>7} better use")
        for r in weekly(load_weekly(args.csv), args.target):
            print(f"{r['week']:10} {r['pool']:10} {r['utilisation']:>6.1%} {r['utilisation_vs_target']:>+9.1%} "
                  f"{r['tokens_per_gpu_hour']:>13,} {r['revenue_per_gpu_hour']:>10.2f} "
                  f"{r['rental_price_per_gpu_hour']:>7.2f} {r['better_use']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
