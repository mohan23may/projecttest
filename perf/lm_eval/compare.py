#!/usr/bin/env python3
"""P3 / A1.13: compare lm-evaluation-harness results of an optimised model against its unoptimised baseline.

    python perf/lm_eval/compare.py --tasks perf/lm_eval/tasks.yaml BASELINE_DIR CANDIDATE_DIR

Each directory is an lm-eval --output_path; the newest results_*.json under it is read (recursively). With samples
(--log_samples) present, the share of documents whose filtered answer differs is reported as output divergence. Only
public benchmark documents are involved; nothing is written. Exit code 1 when a metric drops by more than its
tolerance or divergence exceeds max_divergence, so no optimised model ships without a pass.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml


def newest_results(directory: Path) -> dict:
    files = sorted(directory.rglob("results_*.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise FileNotFoundError(f"no results_*.json under {directory}")
    return json.loads(files[-1].read_text())


def samples(directory: Path, task: str) -> dict:
    """doc_id -> filtered answer, from the newest samples_<task>_*.jsonl."""
    files = sorted(directory.rglob(f"samples_{task}_*.jsonl"), key=lambda p: p.stat().st_mtime)
    if not files:
        return {}
    out = {}
    for line in files[-1].read_text().splitlines():
        if line.strip():
            s = json.loads(line)
            out[s["doc_id"]] = json.dumps(s.get("filtered_resps"), sort_keys=True)
    return out


def divergence(base: dict, cand: dict) -> float | None:
    common = set(base) & set(cand)
    if not common:
        return None
    return sum(base[d] != cand[d] for d in common) / len(common)


def compare(baseline: dict, candidate: dict, tasks: list[dict]) -> list[dict]:
    rows = []
    for t in tasks:
        b = baseline["results"].get(t["name"], {}).get(t["metric"])
        c = candidate["results"].get(t["name"], {}).get(t["metric"])
        if b is None or c is None:
            rows.append({"task": t["name"], "metric": t["metric"], "baseline": b, "candidate": c, "delta": None,
                         "tolerance": t["tolerance"], "pass": False, "reason": "missing result"})
            continue
        delta = c - b
        rows.append({"task": t["name"], "metric": t["metric"], "baseline": b, "candidate": c, "delta": delta,
                     "tolerance": t["tolerance"], "pass": delta >= -t["tolerance"], "reason": ""})
    return rows


def _fmt(v) -> str:
    return f"{v:>9.4f}" if isinstance(v, (int, float)) else f"{'-':>9}"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tasks", type=Path, default=Path(__file__).with_name("tasks.yaml"))
    p.add_argument("baseline", type=Path)
    p.add_argument("candidate", type=Path)
    args = p.parse_args(argv)
    spec = yaml.safe_load(args.tasks.read_text())
    rows = compare(newest_results(args.baseline), newest_results(args.candidate), spec["tasks"])
    ok = True
    print(f"{'task':16} {'metric':30} {'baseline':>9} {'candidate':>9} {'delta':>8} {'tol':>6} result")
    for r in rows:
        ok &= r["pass"]
        delta = f"{r['delta']:>+8.4f}" if r["delta"] is not None else f"{'-':>8}"
        print(f"{r['task']:16} {r['metric']:30} {_fmt(r['baseline'])} {_fmt(r['candidate'])} {delta} "
              f"{r['tolerance']:>6.3f} {'PASS' if r['pass'] else 'FAIL ' + r['reason']}")
    for t in spec["tasks"]:
        div = divergence(samples(args.baseline, t["name"]), samples(args.candidate, t["name"]))
        if div is not None:
            passed = div <= spec["max_divergence"]
            ok &= passed
            print(f"divergence {t['name']}: {div:.2%} (max {spec['max_divergence']:.0%}) {'PASS' if passed else 'FAIL'}")
    print("quality gate:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
