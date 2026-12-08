"""P3 quality gate: compare.py refuses an optimised model whose scores drop past tolerance or whose answers diverge."""
import json
from pathlib import Path

import compare

TASKS = Path(__file__).resolve().parents[1] / "lm_eval" / "tasks.yaml"


def _run(path: Path, scores: dict, answers: dict | None = None):
    path.mkdir(parents=True)
    (path / "results_2026-12-08.json").write_text(json.dumps({"results": scores}))
    if answers:
        lines = [json.dumps({"doc_id": d, "filtered_resps": [a]}) for d, a in answers.items()]
        (path / "samples_gsm8k_2026-12-08.jsonl").write_text("\n".join(lines))


def _scores(delta=0.0):
    names = {"mmlu": "acc,none", "arc_challenge": "acc_norm,none", "hellaswag": "acc_norm,none",
             "truthfulqa_mc2": "acc,none", "gsm8k": "exact_match,strict-match", "ifeval": "prompt_level_strict_acc,none"}
    return {t: {m: 0.7 + delta} for t, m in names.items()}


def test_p3_within_tolerance_passes(tmp_path):
    _run(tmp_path / "b", _scores(), {i: "4" for i in range(100)})
    _run(tmp_path / "c", _scores(-0.005), {i: ("4" if i >= 2 else "5") for i in range(100)})
    assert compare.main(["--tasks", str(TASKS), str(tmp_path / "b"), str(tmp_path / "c")]) == 0


def test_p3_score_drop_fails(tmp_path):
    _run(tmp_path / "b", _scores())
    _run(tmp_path / "c", _scores(-0.03))
    assert compare.main(["--tasks", str(TASKS), str(tmp_path / "b"), str(tmp_path / "c")]) == 1


def test_p3_divergence_fails(tmp_path):
    _run(tmp_path / "b", _scores(), {i: "4" for i in range(100)})
    _run(tmp_path / "c", _scores(), {i: ("4" if i >= 10 else "5") for i in range(100)})
    assert compare.main(["--tasks", str(TASKS), str(tmp_path / "b"), str(tmp_path / "c")]) == 1


def test_p3_missing_task_fails(tmp_path):
    cand = _scores()
    del cand["ifeval"]
    _run(tmp_path / "b", _scores())
    _run(tmp_path / "c", cand)
    rows = compare.compare(compare.newest_results(tmp_path / "b"), compare.newest_results(tmp_path / "c"),
                           [{"name": "ifeval", "metric": "prompt_level_strict_acc,none", "tolerance": 0.02}])
    assert rows[0]["pass"] is False and rows[0]["reason"] == "missing result"
