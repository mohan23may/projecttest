"""EvalAdapter (SPEC.md section 3): a Kubernetes Job running lm-evaluation-harness on a candidate and its baseline.

Section 7 does not give this protocol, so it follows the TrainingAdapter: submit, then poll status. The mock scores on
a timer; scores are deterministic, and tests can set the candidate's lead over the baseline.
"""
import hashlib
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .. import config

# Suite name -> lm-evaluation-harness tasks.
SUITES = {
    "general": ["mmlu", "arc_challenge", "hellaswag"],
    "reasoning": ["gsm8k"],
    "truthfulness": ["truthfulqa_mc2"],
}


@dataclass(frozen=True)
class EvalTarget:
    artifact_uri: str
    kind: str                  # full | lora
    base_model: str | None     # for a LoRA adapter, the model it loads on


@dataclass(frozen=True)
class EvalSpec:
    organisation_id: str
    project_id: str
    evaluation_id: str
    candidate: EvalTarget
    baseline: EvalTarget
    tasks: list[str]


@dataclass
class EvalStatus:
    state: str                 # queued | running | succeeded | failed
    results: dict = field(default_factory=dict)   # {"candidate": {task: score}, "baseline": {task: score}}
    message: str | None = None
    started_at: float | None = None
    finished_at: float | None = None


@dataclass(frozen=True)
class JudgeSpec:
    """LLM-as-judge comparison: the candidate and the base answer the validation prompts; a serverless judge model
    picks the better answer of each pair, asked twice with the order swapped (position bias). Scores only come back;
    the prompts, answers and the judge's reasons are not kept."""
    organisation_id: str
    project_id: str
    judge_id: str
    candidate: EvalTarget
    baseline: EvalTarget
    prompts_uri: str          # validation prompts in the project's storage
    judge_model: str
    max_prompts: int = 200


class EvalAdapter(Protocol):
    def submit(self, spec: EvalSpec) -> str: ...
    def status(self, external_id: str) -> EvalStatus: ...
    def judge(self, spec: JudgeSpec) -> str: ...
    def judge_status(self, external_id: str) -> EvalStatus: ...   # results: {n, wins, losses, ties, win_rate, ...}


def _score(task: str, uri: str) -> float:
    h = int(hashlib.sha256(f"{task}:{uri}".encode()).hexdigest()[:8], 16)
    return round(0.45 + (h % 300) / 1000, 4)


class MockEval:
    def __init__(self, queued_seconds: float | None = None, running_seconds: float | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.queued = config.MOCK_EVAL_QUEUED_SECONDS if queued_seconds is None else queued_seconds
        self.running = config.MOCK_EVAL_RUNNING_SECONDS if running_seconds is None else running_seconds
        self.clock = clock
        self.lead = 0.02           # the candidate's score minus the baseline's, per task; tests change it
        self.fail_next = False
        self.jobs: dict[str, dict] = {}
        self.calls: list[tuple] = []

    def submit(self, spec):
        external_id = "eval-" + uuid.uuid4().hex[:12]
        self.jobs[external_id] = {"spec": spec, "submitted": self.clock(), "lead": self.lead, "fail": self.fail_next}
        self.fail_next = False
        self.calls.append(("submit", spec.evaluation_id, tuple(spec.tasks)))
        return external_id

    def status(self, external_id):
        j = self.jobs.get(external_id)
        if j is None:
            return EvalStatus("failed", message="Unknown evaluation")
        now, start = self.clock(), j["submitted"] + self.queued
        end = start + self.running
        if now < start:
            return EvalStatus("queued")
        if now < end:
            return EvalStatus("running", started_at=start)
        if j["fail"]:
            return EvalStatus("failed", message="Mock failure: harness crashed", started_at=start, finished_at=end)
        spec = j["spec"]
        baseline = {t: _score(t, spec.baseline.artifact_uri) for t in spec.tasks}
        candidate = {t: round(min(1.0, max(0.0, s + j["lead"])), 4) for t, s in baseline.items()}
        return EvalStatus("succeeded", {"candidate": candidate, "baseline": baseline}, started_at=start, finished_at=end)


    def judge(self, spec):
        external_id = "judge-" + uuid.uuid4().hex[:12]
        self.jobs[external_id] = {"spec": spec, "submitted": self.clock(), "lead": self.lead, "fail": self.fail_next}
        self.fail_next = False
        self.calls.append(("judge", spec.judge_id, spec.judge_model))
        return external_id

    def judge_status(self, external_id):
        j = self.jobs.get(external_id)
        if j is None:
            return EvalStatus("failed", message="Unknown judge run")
        now, start = self.clock(), j["submitted"] + self.queued
        end = start + self.running
        if now < start:
            return EvalStatus("queued")
        if now < end:
            return EvalStatus("running", started_at=start)
        if j["fail"]:
            return EvalStatus("failed", message="Mock failure: judge unavailable", started_at=start, finished_at=end)
        spec = j["spec"]
        n = spec.max_prompts
        h = int(hashlib.sha256(f"{spec.candidate.artifact_uri}:{spec.judge_model}".encode()).hexdigest()[:6], 16)
        share = min(0.95, max(0.05, 0.5 + j["lead"] * 6 + (h % 100) / 1000))     # the lead moves the win rate
        ties = int(n * 0.08)
        wins = round((n - ties) * share)
        losses = n - ties - wins
        return EvalStatus("succeeded", {"n": n, "wins": wins, "losses": losses, "ties": ties,
                                        "win_rate": round((wins + ties / 2) / n, 4), "judge_model": spec.judge_model,
                                        "position_swapped": True}, started_at=start, finished_at=end)


class NotBuiltEval:
    def __getattr__(self, name):
        raise NotImplementedError("Kubernetes evaluation adapter is phase 6 (SPEC.md 11)")


_instance = None


def get_eval() -> EvalAdapter:
    global _instance
    if _instance is None:
        _instance = MockEval() if config.EVAL_ADAPTER == "mock" else NotBuiltEval()
    return _instance
