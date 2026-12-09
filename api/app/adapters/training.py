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
    # Fine-tuning methods (docs/FINE-TUNING.md). Defaults keep the phase 3 LoRA SFT job unchanged.
    objective: str = "sft"           # sft | dpo | rft | distillation | pretrain | vision_sft
    dataset_kind: str = "chat"
    validation_uri: str | None = None
    validation_split: float = 0.0
    reward: dict | None = None       # graders; an LLM judge's rubric is a storage URI here, never text
    teacher_model: str | None = None
    num_nodes: int = 1
    resume_from: str | None = None   # checkpoint URI
    resume_step: int = 0
    total_steps: int = 0
    namespace: str = ""
    queue: str = "default"
    template: str = "default"
    run_dir: str = ""                # config, logs, metrics and checkpoints of the run
    params_b: float = 0.0            # base model size, for checkpoint sizes
    training_tokens: int = 0
    training_seconds: float = 0.0    # the estimate's optimizer seconds at the sizing MFU (the mock's step time)         # tokens the trainer is expected to process (the estimate), for the mock's timings
    # A stable key for the mock's run-to-run variation (step times, throughput): the same run gives the same numbers on
    # every read, and wherever it is replayed (the in-browser API reseeds its ids on each load). Empty: the job id.
    seed: str = ""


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
    # Monitoring (docs/FINE-TUNING.md): numeric series only, and the checkpoints written so far.
    def metrics(self, external_id: str) -> list[dict]: ...        # [{step, loss, eval_loss, learning_rate, ...}]
    def checkpoints(self, external_id: str) -> list[dict]: ...    # [{step, uri, size_bytes, eval_loss}]
    def submitted_at(self, external_id: str) -> float | None: ...  # when the job was handed to the queue (epoch seconds)


METRIC_KEYS = ("epoch", "loss", "eval_loss", "learning_rate", "grad_norm", "tokens_per_second", "reward_mean", "reward_std",
               "reward_margin", "reward_accuracy", "kl",
               # timings for the training measures (docs/MEASUREMENTS.md): mean seconds per optimizer step since the last
               # logged point, and seconds spent on start-up (image pull, weights load), a checkpoint save or a restart
               "step_time_s", "startup_s", "checkpoint_save_s", "restart_s")


def _noise(job_id: str, step: int, key: str) -> float:
    import hashlib
    return (int(hashlib.sha256(f"{job_id}:{step}:{key}".encode()).hexdigest()[:6], 16) / 0xFFFFFF) - 0.5


def mock_point(spec: TrainingJobSpec, step: int, total: int, with_eval: bool) -> dict:
    """One logged step of the mock trainer: curves shaped like real runs of each objective, numbers only."""
    import math
    x = step / max(total, 1)
    hp = spec.hyperparams or {}
    lr0 = float(hp.get("learning_rate", 2e-4))
    warm = max(float(hp.get("warmup_ratio", 0.1)), 1e-9)
    lr = lr0 * (x / warm if x < warm else 0.5 * (1 + math.cos(math.pi * (x - warm) / (1 - warm))))
    n = lambda k, a: a * _noise(spec.seed or spec.job_id, step, k)
    p = {"step": step, "epoch": round(x * float(hp.get("epochs", 1)), 3), "learning_rate": float(f"{lr:.4g}"),
         "grad_norm": round(0.35 + 1.1 * math.exp(-5 * x) + n("g", 0.12), 4)}
    if spec.objective == "dpo":
        p["loss"] = round(0.25 + 0.443 * math.exp(-3.2 * x) + n("l", 0.04), 4)
        p["reward_margin"] = round(3.1 * (1 - math.exp(-3 * x)) + n("m", 0.25), 4)
        p["reward_accuracy"] = round(min(1.0, 0.5 + 0.42 * (1 - math.exp(-4 * x)) + n("a", 0.04)), 4)
    elif spec.objective == "rft":
        p["loss"] = round(0.002 + n("l", 0.01), 5)
        p["reward_mean"] = round(0.21 + 0.53 * (1 - math.exp(-2.6 * x)) + n("r", 0.05), 4)
        p["reward_std"] = round(0.32 - 0.12 * x + n("s", 0.03), 4)
        p["kl"] = round(0.001 + 0.028 * x + n("k", 0.002), 5)
    else:
        start, end = (2.6, 1.55) if spec.objective == "pretrain" else (1.95, 0.52)
        p["loss"] = round(end + (start - end) * math.exp(-4 * x) + n("l", 0.06), 4)
    if with_eval and spec.objective != "rft":
        p["eval_loss"] = round(p["loss"] + 0.05 + 0.12 * x ** 3 + n("e", 0.01), 4)
    return p


def checkpoint_bytes(spec: TrainingJobSpec) -> int:
    rank = int((spec.hyperparams or {}).get("lora_rank", 16))
    return rank * 2_621_440 if spec.method == "lora" else int((spec.params_b or 8) * 2e9)


def save_seconds(spec: TrainingJobSpec) -> float:
    return checkpoint_bytes(spec) / 1.5e9 + 4.0


def mock_timeline(spec: TrainingJobSpec, total: int, running: float) -> dict:
    """How the mock spends a run's `running` seconds: start-up (image pull, weights load), one save per checkpoint (its
    size at 1.5 GB/s plus 4 s), one restart for a long run on 8 or more GPUs (half a start-up plus the steps since the
    last checkpoint, done again), and the optimizer steps. Overheads are capped at half the run so that the short runs
    of tests stay sensible. Numbers only."""
    first = spec.resume_step
    steps = max(total - first, 1)
    every = int((spec.hyperparams or {}).get("checkpoint_every_steps", 100))
    saves = sum(1 for s in range(every, total + 1, every) if s > first)
    startup = min(600.0, 0.05 * running)
    save = save_seconds(spec)
    restart_at = first + steps * 3 // 5 if spec.gpu_count >= 8 and steps >= 20 else None
    lost = (restart_at - max(first, restart_at // every * every)) if restart_at is not None else 0
    restart_fixed = 0.5 * startup if restart_at is not None else 0.0
    fixed = startup + saves * save + restart_fixed
    k = min(1.0, 0.5 * running / fixed) if fixed > 0 else 1.0
    startup, save, restart_fixed = startup * k, save * k, restart_fixed * k
    step_time = max(running - startup - saves * save - restart_fixed, 1e-6) / (steps + lost)
    if spec.training_seconds and total:
        # A run as long as its estimate: steps at the sizing throughput (within 5% either way), and start-up takes the rest.
        st = spec.training_seconds / total * (1 + 0.1 * _noise(spec.seed or spec.job_id, 0, "mfu"))
        rest = running - st * (steps + lost) - save_seconds(spec) * saves - (60.0 if restart_at is not None else 0.0)
        if rest >= 1.0:
            step_time, save, startup = st, save_seconds(spec), rest
            restart_fixed = 60.0 if restart_at is not None else 0.0
    hp = spec.hyperparams or {}
    per_step = spec.training_tokens / total if spec.training_tokens and total else \
        int(hp.get("batch_size", 16)) * min(int(hp.get("max_seq_length", 2048)), 1024) // 2
    return {"startup_s": startup, "save_s": save, "step_time_s": step_time, "tokens_per_step": per_step, "every": every,
            "restart_at": restart_at, "restart_s": restart_fixed + lost * step_time}


def mock_timing(spec: TrainingJobSpec, step: int, t: dict, first_logged: bool) -> dict:
    """The timing keys the mock trainer logs at one step (see mock_timeline)."""
    st = t["step_time_s"] * (1 + 0.06 * _noise(spec.seed or spec.job_id, step, "st"))
    out = {"step_time_s": round(st, 3), "tokens_per_second": round(t["tokens_per_step"] / st, 1)}
    if first_logged:
        out["startup_s"] = round(t["startup_s"], 1)
    if step % t["every"] == 0:
        out["checkpoint_save_s"] = round(t["save_s"], 1)
    if step == t["restart_at"]:
        out["restart_s"] = round(t["restart_s"], 1)
    return out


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
        self.jobs[external_id] = {"spec": job, "submitted": self.clock(), "cancelled_at": None, "fail": self.fail_next,
                                  "running": self.running}
        self.fail_next = False
        self.calls.append(("submit", job.job_id, job.base_model, job.dataset_uri))
        return external_id

    def _phase(self, j) -> tuple[str, float, float | None, float | None]:
        now = j["cancelled_at"] or self.clock()
        start = j["submitted"] + self.queued
        end = start + j.get("running", self.running)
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
            return JobStatus("running", int((now - start) * gpus), started_at=start,
                             metrics={"step": self._step(j), "total_steps": self._total(j)})
        seconds = int(j.get("running", self.running) * gpus)
        if j["fail"]:
            return JobStatus("failed", seconds, message="Mock failure: loss diverged", started_at=start, finished_at=end)
        pts = self.metrics(external_id)
        final = pts[-1].get("loss") if pts else 0.42
        return JobStatus("succeeded", seconds, artifact_uri=j["spec"].output_uri, started_at=start, finished_at=end,
                         metrics={"final_loss": final, "step": self._total(j), "total_steps": self._total(j)})

    @staticmethod
    def _total(j) -> int:
        return max(j["spec"].total_steps or 10, j["spec"].resume_step + 1)

    def _step(self, j) -> int:
        """Steps done so far: from the resume point to the total, in proportion to the time run."""
        phase, now, start, end = self._phase(j)
        total, first = self._total(j), j["spec"].resume_step
        if phase == "queued" or start is None:
            return first
        if phase == "done" and not j["cancelled_at"]:
            return total if not j["fail"] else first + (total - first) * 2 // 3
        frac = min(1.0, (now - start) / max(j.get("running", self.running), 1e-9))
        return first + int((total - first) * frac)

    def metrics(self, external_id):
        j = self.jobs.get(external_id)
        if j is None:
            return []
        spec, total = j["spec"], self._total(j)
        step, first = self._step(j), spec.resume_step
        every = max(1, total // 60)
        with_eval = bool(spec.validation_uri or spec.validation_split)
        ckpt = int((spec.hyperparams or {}).get("checkpoint_every_steps", 100))
        t = mock_timeline(spec, total, j.get("running", self.running))
        steps = [s for s in range(first + 1, step + 1) if s % every == 0 or s % ckpt == 0 or s == total or s == t["restart_at"]]
        return [{**mock_point(spec, s, total, with_eval and (s % ckpt == 0 or s == total)), **mock_timing(spec, s, t, i == 0)}
                for i, s in enumerate(steps)]

    def submitted_at(self, external_id):
        j = self.jobs.get(external_id)
        return j["submitted"] if j else None

    def checkpoints(self, external_id):
        j = self.jobs.get(external_id)
        if j is None:
            return []
        spec, total = j["spec"], self._total(j)
        step = self._step(j)
        every = int((spec.hyperparams or {}).get("checkpoint_every_steps", 100))
        steps = [s for s in range(every, step + 1, every) if s > spec.resume_step]
        if step == total and self.status(external_id).state == "succeeded" and total not in steps:
            steps.append(total)
        base = spec.run_dir or spec.output_uri.rsplit("/", 1)[0]
        with_eval = bool(spec.validation_uri or spec.validation_split)
        size = checkpoint_bytes(spec)
        out = []
        for s in steps:
            p = mock_point(spec, s, total, with_eval)
            out.append({"step": s, "uri": f"{base}/checkpoints/checkpoint-{s}", "size_bytes": size, "eval_loss": p.get("eval_loss")})
        return out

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
        total = self._total(j)
        if spec.objective == "distillation":
            yield f"teacher {spec.teacher_model}: answering the prompts through the AI gateway batch API"
        if spec.resume_from:
            yield f"resuming from {spec.resume_from} at step {spec.resume_step}"
        saved = {c["step"]: c["uri"] for c in self.checkpoints(external_id)}
        for p in self.metrics(external_id):
            extra = "".join(f" {k} {p[k]}" for k in ("eval_loss", "reward_mean", "reward_margin") if k in p)
            yield f"step {p['step']}/{total} loss {p['loss']:.3f} lr {p['learning_rate']:.3g}{extra}"
            if p["step"] in saved:
                yield f"checkpoint saved at step {p['step']}: {saved.pop(p['step'])}"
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

    def metrics(self, external_id):
        """The trainer's `epoch E step S/T loss L` lines, as numbers."""
        import re
        d = self._dir(external_id)
        lines = (d / "train.log").read_text(errors="replace").splitlines() if (d / "train.log").exists() else []
        out = []
        for line in lines:
            m = re.match(r"epoch (\d+) step (\d+)/(\d+) loss ([\d.]+)", line)
            if m:
                out.append({"step": len(out) + 1, "epoch": int(m[1]), "loss": float(m[4])})
        return out

    def checkpoints(self, external_id):
        return []                     # the local trainer saves only the final adapter

    def submitted_at(self, external_id):
        import json
        d = self._dir(external_id)
        return json.loads((d / "job.json").read_text())["started_at"] if (d / "job.json").exists() else None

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
        raise NotImplementedError(f"TRAINING_ADAPTER={config.TRAINING_ADAPTER} is not an adapter (mock | local | k8s)")


from .training_k8s import KubeTraining  # noqa: E402  (uses TrainingJobSpec and JobStatus above)

_instance = None


def get_training() -> TrainingAdapter:
    global _instance
    if _instance is None:
        _instance = {"mock": MockTraining, "local": LocalTraining,
                     "k8s": lambda: KubeTraining(config.KUBE_API_URL)}.get(config.TRAINING_ADAPTER, NotBuiltTraining)()
    return _instance
