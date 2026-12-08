"""TrainingAdapter (SPEC.md section 7). The mock advances a job from queued to running to succeeded on a timer and
writes a placeholder artifact location, so the whole flow runs without GPUs."""
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Iterator, Protocol

from .. import config


@dataclass(frozen=True)
class TrainingJobSpec:
    organisation_id: str
    project_id: str
    job_id: str
    base_model: str          # Hugging Face id or artifact of the base
    dataset_uri: str
    method: str              # lora
    hyperparams: dict
    gpu_type: str
    gpu_count: int
    output_uri: str          # where the trainer writes the adapter


@dataclass
class JobStatus:
    state: str               # queued | running | succeeded | failed | cancelled
    gpu_seconds: int = 0
    artifact_uri: str | None = None
    message: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    metrics: dict = field(default_factory=dict)


class TrainingAdapter(Protocol):
    def submit(self, job: TrainingJobSpec) -> str: ...
    def status(self, external_id: str) -> JobStatus: ...
    def cancel(self, external_id: str) -> None: ...
    def logs(self, external_id: str) -> Iterator[str]: ...


class MockTraining:
    def __init__(self, queued_seconds: float | None = None, running_seconds: float | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.queued = config.MOCK_TRAINING_QUEUED_SECONDS if queued_seconds is None else queued_seconds
        self.running = config.MOCK_TRAINING_RUNNING_SECONDS if running_seconds is None else running_seconds
        self.clock = clock
        self.jobs: dict[str, dict] = {}
        self.calls: list[tuple] = []
        self.fail_next = False             # tests set this to make the next job fail

    def submit(self, job):
        external_id = "train-" + uuid.uuid4().hex[:12]
        self.jobs[external_id] = {"spec": job, "submitted": self.clock(), "cancelled_at": None, "fail": self.fail_next}
        self.fail_next = False
        self.calls.append(("submit", job.job_id, job.base_model, job.dataset_uri))
        return external_id

    def _phase(self, j) -> tuple[str, float, float | None, float | None]:
        now = j["cancelled_at"] or self.clock()
        start = j["submitted"] + self.queued
        end = start + self.running
        if now < start:
            return "queued", now, None, None
        if now < end:
            return "running", now, start, None
        return "done", now, start, end

    def status(self, external_id):
        j = self.jobs.get(external_id)
        if j is None:
            return JobStatus("failed", message="Unknown job")
        phase, now, start, end = self._phase(j)
        gpus = j["spec"].gpu_count
        if j["cancelled_at"] is not None:
            return JobStatus("cancelled", int((now - start) * gpus) if start else 0, started_at=start, finished_at=now)
        if phase == "queued":
            return JobStatus("queued")
        if phase == "running":
            return JobStatus("running", int((now - start) * gpus), started_at=start)
        seconds = int(self.running * gpus)
        if j["fail"]:
            return JobStatus("failed", seconds, message="Mock failure: loss diverged", started_at=start, finished_at=end)
        return JobStatus("succeeded", seconds, artifact_uri=j["spec"].output_uri, started_at=start, finished_at=end,
                         metrics={"final_loss": 0.42})

    def cancel(self, external_id):
        self.calls.append(("cancel", external_id))
        j = self.jobs.get(external_id)
        if j is not None and j["cancelled_at"] is None:
            j["cancelled_at"] = self.clock()

    def logs(self, external_id):
        j = self.jobs.get(external_id)
        if j is None:
            return
        spec = j["spec"]
        yield f"job {spec.job_id}: {spec.method} on {spec.base_model}, {spec.gpu_count} x {spec.gpu_type}"
        yield "queued, waiting for GPUs"          # the log only grows, so a follower can resume by line count
        state = self.status(external_id)
        if state.state == "queued":
            return
        steps = 10
        done = steps if state.state in ("succeeded", "failed") else max(1, int(steps * (state.gpu_seconds / spec.gpu_count) / max(self.running, 1e-9)))
        for step in range(1, min(done, steps) + 1):
            yield f"step {step}/{steps} loss {2.0 - 1.58 * step / steps:.3f}"
        if state.state != "running":
            yield f"finished: {state.state}" + (f" ({state.message})" if state.message else "")


class NotBuiltTraining:
    def __getattr__(self, name):
        raise NotImplementedError("Kubernetes training adapter is phase 6 (SPEC.md 11)")


_instance = None


def get_training() -> TrainingAdapter:
    global _instance
    if _instance is None:
        _instance = MockTraining() if config.TRAINING_ADAPTER == "mock" else NotBuiltTraining()
    return _instance
