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


def _write_samples(path: Path, task: str, answers: dict, date: str = "2026-12-08T10-11-12.123456"):
    path.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"doc_id": d, "filtered_resps": a}) for d, a in answers.items()]
    (path / f"samples_{task}_{date}.jsonl").write_text("\n".join(lines))


def test_divergence_applies_to_generative_tasks_only(tmp_path):
    """Multiple-choice samples hold log-likelihood floats (lm_eval evaluator.py:627-629): a tiny numeric change in every
    document must not fail the gate. gsm8k and ifeval (generate_until) are still checked."""
    _run(tmp_path / "b", _scores())
    _run(tmp_path / "c", _scores())
    for name in ("hellaswag", "arc_challenge"):
        _write_samples(tmp_path / "b", name, {i: [[-1.25, False], [-2.5, False]] for i in range(50)})
        _write_samples(tmp_path / "c", name, {i: [[-1.2501, False], [-2.4999, False]] for i in range(50)})
    assert compare.main(["--tasks", str(TASKS), str(tmp_path / "b"), str(tmp_path / "c")]) == 0
    _write_samples(tmp_path / "b", "ifeval", {i: ["a"] for i in range(20)})
    _write_samples(tmp_path / "c", "ifeval", {i: ["a" if i else "b"] for i in range(20)})       # 5% at the limit: pass
    assert compare.main(["--tasks", str(TASKS), str(tmp_path / "b"), str(tmp_path / "c")]) == 0
    _write_samples(tmp_path / "c", "ifeval", {i: ["a" if i > 1 else "b"] for i in range(20)}, date="2026-12-09T00-00-00.0")
    assert compare.main(["--tasks", str(TASKS), str(tmp_path / "b"), str(tmp_path / "c")]) == 1


def test_tasks_yaml_marks_only_gsm8k_and_ifeval_generative():
    import yaml
    spec = yaml.safe_load(TASKS.read_text())
    assert {t["name"] for t in spec["tasks"] if compare.generative(t)} == {"gsm8k", "ifeval"}


def test_group_samples_read_every_subtask(tmp_path):
    """mmlu writes one samples file per subject; all of them are read (newest per subject), not only the newest file."""
    _write_samples(tmp_path, "mmlu_abstract_algebra", {0: ["x"], 1: ["y"]}, date="2026-12-08T10-00-00.0")
    _write_samples(tmp_path, "mmlu_anatomy", {0: ["z"]}, date="2026-12-08T10-05-00.0")
    _write_samples(tmp_path, "mmlu_anatomy", {0: ["old"]}, date="2026-12-07T10-05-00.0")
    import os
    os.utime(tmp_path / "samples_mmlu_anatomy_2026-12-07T10-05-00.0.jsonl", (1, 1))
    got = compare.samples(tmp_path, "mmlu")
    assert got[("mmlu_abstract_algebra", 0)] == '["x"]' and got[("mmlu_anatomy", 0)] == '["z"]'
    assert len(got) == 3
