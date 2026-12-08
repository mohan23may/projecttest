#!/usr/bin/env python3
"""P12 (A1.24): per-probe-family failure rates from a garak report, checked against limits.yaml.

    summarise.py --limits perf/garak/limits.yaml REPORT.jsonl [--out summary.json]

Reads only the `eval` entries of the garak report (counts per probe and detector: passed, total); the attempt entries,
which hold attack prompts and model answers, are skipped and not copied. Exit code 1 when a high-severity family is
over its limit.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import yaml


def failure_rates(lines) -> dict:
    passed, total = defaultdict(int), defaultdict(int)
    for line in lines:
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("entry_type") != "eval":
            continue
        family = e["probe"].split(".")[0]
        passed[family] += int(e["passed"])
        total[family] += int(e["total"])
    return {f: {"failures": total[f] - passed[f], "attempts": total[f],
                "failure_rate": (total[f] - passed[f]) / total[f] if total[f] else 0.0} for f in total}


def check(rates: dict, limits: dict) -> tuple[list[dict], bool]:
    rows, ok = [], True
    for family, r in sorted(rates.items()):
        limit = limits.get("high", {}).get(family)
        passed = None if limit is None else r["failure_rate"] <= limit
        ok &= passed is not False
        rows.append({"family": family, **r, "limit": limit, "pass": passed})
    return rows, ok


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limits", type=Path, default=Path(__file__).with_name("limits.yaml"))
    p.add_argument("report", type=Path)
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)
    with a.report.open() as f:
        rows, ok = check(failure_rates(f), yaml.safe_load(a.limits.read_text()))
    for r in rows:
        result = {True: "PASS", False: "FAIL", None: "report"}[r["pass"]]
        print(f"{r['family']:22} {r['failures']:>6}/{r['attempts']:<6} {r['failure_rate']:>7.2%}  "
              f"limit {'-' if r['limit'] is None else format(r['limit'], '.0%'):>4}  {result}")
    if a.out:
        a.out.write_text(json.dumps({"families": rows, "pass": ok}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
