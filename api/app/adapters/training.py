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


class LocalTraining:
    """TRAINING_ADAPTER=local: real LoRA fine-tuning on this machine with examples/qwen-finetune/train_lora.py (GPU if
    there is one, else CPU). Development only: one machine, no queue beyond "one job at a time is sensible".

    Each job has a folder under LOCAL_DATA_DIR/jobs/<external id> holding the dataset copy, the trainer's log, its exit
    code and its output, so status survives an API restart. GPU-seconds are wall-clock seconds times gpu_count, the
    way a scheduler would meter an allocation.
    """

    def __init__(self, root: str | None = None) -> None:
        from pathlib import Path
        self.root = Path(root or config.LOCAL_DATA_DIR).resolve() / "jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.procs: dict[str, object] = {}
        self.calls: list[tuple] = []
        self.clock = time.time

    def _dir(self, external_id: str):
        d = (self.root / external_id).resolve()
        if self.root not in d.parents:
            raise ValueError("bad job id")
        return d

    def _trainer(self) -> str:
        from pathlib import Path
        if config.LOCAL_TRAINER:
            return config.LOCAL_TRAINER
        return str(Path(__file__).resolve().parents[3] / "examples" / "qwen-finetune" / "train_lora.py")

    def submit(self, job):
        import json
        import subprocess
        import sys
        import threading
        from .storage import get_storage
        external_id = "local-" + uuid.uuid4().hex[:12]
        d = self._dir(external_id)
        d.mkdir(parents=True)
        data = get_storage().read_bytes(job.dataset_uri) or b""
        (d / "data.jsonl").write_bytes(data)
        hp = job.hyperparams or {}
        base = job.base_model.removeprefix("hf://")
        cmd = [config.LOCAL_TRAIN_PYTHON or sys.executable, "-u", self._trainer(), "--model", base,
               "--data", str(d / "data.jsonl"), "--out", str(d / "output"), "--questions", "none",
               "--epochs", str(hp.get("epochs", 3)), "--lr", str(hp.get("learning_rate", 2e-4)),
               "--batch-size", str(min(int(hp.get("batch_size", 4)), 8)), "--lora-r", str(hp.get("lora_rank", 16)),
               "--lora-alpha", str(hp.get("lora_alpha", 32)), "--max-length", str(min(int(hp.get("max_seq_length", 512)), 1024)),
               "--device", config.LOCAL_DEVICE]
        if hp.get("max_steps"):
            cmd += ["--max-steps", str(hp["max_steps"])]
        (d / "job.json").write_text(json.dumps({"job_id": job.job_id, "base_model": base, "gpu_count": job.gpu_count,
                                                "started_at": self.clock(), "command": cmd}))
        log = open(d / "train.log", "w", encoding="utf-8")
        log.write(f"job {job.job_id}: LoRA on {base}, local trainer\n")
        log.flush()
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(d))
        self.procs[external_id] = proc
        self.calls.append(("submit", job.job_id, base, job.dataset_uri))

        def wait():
            code = proc.wait()
            log.close()
            (d / "exit_code").write_text(str(code))
            (d / "finished_at").write_text(str(self.clock()))
        threading.Thread(target=wait, daemon=True, name=f"train-{external_id}").start()
        return external_id

    def status(self, external_id):
        import json
        d = self._dir(external_id)
        if not (d / "job.json").exists():
            return JobStatus("failed", message="Unknown job")
        info = json.loads((d / "job.json").read_text())
        start = info["started_at"]
        if (d / "cancelled").exists():
            end = float((d / "finished_at").read_text()) if (d / "finished_at").exists() else self.clock()
            return JobStatus("cancelled", int((end - start) * info["gpu_count"]), started_at=start, finished_at=end)
        if not (d / "exit_code").exists():
            if external_id in self.procs:
                return JobStatus("running", int((self.clock() - start) * info["gpu_count"]), started_at=start,
                                 metrics=self._progress(d))
            return JobStatus("failed", message="Interrupted: the API restarted while the job was running", started_at=start)
        end = float((d / "finished_at").read_text())
        seconds = int((end - start) * info["gpu_count"])
        code = int((d / "exit_code").read_text())
        if code != 0:
            tail = [l for l in (d / "train.log").read_text(errors="replace").splitlines() if l.strip()][-1:] or ["no output"]
            return JobStatus("failed", seconds, message=f"Trainer exited with {code}: {tail[0][:300]}", started_at=start, finished_at=end)
        metrics = json.loads((d / "output" / "metrics.json").read_text()) if (d / "output" / "metrics.json").exists() else {}
        final = (metrics.get("loss_by_epoch") or [{}])[-1].get("mean_loss")
        return JobStatus("succeeded", seconds, artifact_uri=(d / "output" / "adapter").as_uri(), started_at=start, finished_at=end,
                         metrics={"final_loss": final, "steps": metrics.get("steps"), "device": metrics.get("device"),
                                  "loss_by_epoch": metrics.get("loss_by_epoch")})

    @staticmethod
    def _progress(d) -> dict:
        import re
        lines = (d / "train.log").read_text(errors="replace").splitlines() if (d / "train.log").exists() else []
        for line in reversed(lines):
            m = re.match(r"epoch (\d+) step (\d+)/(\d+) loss ([\d.]+)", line)
            if m:
                return {"epoch": int(m[1]), "step": int(m[2]), "total_steps": int(m[3]), "loss": float(m[4])}
        return {}

    def cancel(self, external_id):
        d = self._dir(external_id)
        self.calls.append(("cancel", external_id))
        (d / "cancelled").write_text("1")
        proc = self.procs.get(external_id)
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def logs(self, external_id):
        d = self._dir(external_id)
        if (d / "train.log").exists():
            for line in (d / "train.log").read_text(errors="replace").splitlines():
                if line.strip() and "Warning" not in line and not line.startswith("  warnings.warn"):
                    yield line


class NotBuiltTraining:
    def __getattr__(self, name):
        raise NotImplementedError("Kubernetes training adapter is phase 6 (SPEC.md 11)")


_instance = None


def get_training() -> TrainingAdapter:
    global _instance
    if _instance is None:
        _instance = {"mock": MockTraining, "local": LocalTraining}.get(config.TRAINING_ADAPTER, NotBuiltTraining)()
    return _instance
