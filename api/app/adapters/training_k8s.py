"""TRAINING_ADAPTER=k8s: fine-tuning jobs as Kubeflow Trainer v2 TrainJobs on the project's Kubernetes cluster.

- submit: writes the config bundle (app/finetuning/trainer.py; URIs and numbers, no data, no secrets) to the run
  folder through the StorageAdapter, then server-side applies the manifests (`PATCH`, apply-patch+yaml): a grader
  Deployment, Service and NetworkPolicy for a customer grader container (RFT), then the TrainJob. The TrainJob is
  created suspended with Kueue's queue label, so Kueue admits it when the project's quota allows.
- status: from the TrainJob's conditions (trainer.kubeflow.org/v1alpha1: `Suspended`, `Complete`, `Failed`). Suspended
  True is queued; Suspended False (reason `Resumed`) marks admission, so its lastTransitionTime is the start; Complete
  or Failed True ends the job at their lastTransitionTime. GPU-seconds are wall time x numNodes x GPUs per node.
- metrics and checkpoints: the trainer image appends numbers to `<run_dir>/trainer_log.jsonl` and checkpoint
  records to `<run_dir>/checkpoints.jsonl`; they are read through the StorageAdapter and only numeric fields kept.
- logs: the pods of the TrainJob's JobSet (label `jobset.sigs.k8s.io/jobset-name`), node 0's `node` container, through
  the pods/log API. Logs are streamed to the caller, never stored.
- cancel: deletes the TrainJob (and grader objects) with foreground propagation.

The bearer token is read from the environment variable named by KUBE_TOKEN_ENV at call time. Tests run this against
httpx.MockTransport with response shapes recorded from the TrainJob schema.
"""
import json
import os
import time
from datetime import datetime
from typing import Callable

import httpx

from .. import config
from .training import METRIC_KEYS, JobStatus, TrainingJobSpec

GROUP_VERSION = "trainer.kubeflow.org/v1alpha1"
PATHS = {"TrainJob": ("apis/trainer.kubeflow.org/v1alpha1", "trainjobs"), "Deployment": ("apis/apps/v1", "deployments"),
         "Service": ("api/v1", "services"), "NetworkPolicy": ("apis/networking.k8s.io/v1", "networkpolicies")}
ALIASES = {"current_steps": "step", "lr": "learning_rate", "rewards/margins": "reward_margin",
           "rewards/accuracies": "reward_accuracy", "reward": "reward_mean"}


class KubeTrainingError(Exception):
    pass


def _ts(value: str | None) -> float | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


class KubeTraining:
    FIELD_MANAGER = "console"

    def __init__(self, base_url: str, token: Callable[[], str] | None = None, client: httpx.Client | None = None,
                 storage=None, clock: Callable[[], float] = time.time) -> None:
        self.token = token or (lambda: os.getenv(config.KUBE_TOKEN_ENV, ""))
        self.client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=15)
        self._storage = storage
        self.clock = clock
        self.calls: list[tuple] = []

    @property
    def storage(self):
        if self._storage is None:
            from .storage import get_storage
            self._storage = get_storage()
        return self._storage

    def _headers(self, extra: dict | None = None) -> dict:
        return {"Authorization": f"Bearer {self.token()}", "Accept": "application/json", **(extra or {})}

    @staticmethod
    def path(kind: str, namespace: str, name: str) -> str:
        prefix, plural = PATHS[kind]
        return f"/{prefix}/namespaces/{namespace}/{plural}/{name}"

    def _apply(self, manifest: dict) -> None:
        md = manifest["metadata"]
        r = self.client.patch(self.path(manifest["kind"], md["namespace"], md["name"]),
                              params={"fieldManager": self.FIELD_MANAGER, "force": "true"}, content=json.dumps(manifest),
                              headers=self._headers({"Content-Type": "application/apply-patch+yaml"}))
        if r.status_code not in (200, 201):
            raise KubeTrainingError(f"apply {manifest['kind']}/{md['name']}: {r.status_code} {r.text[:200]}")

    def submit(self, job: TrainingJobSpec) -> str:
        from ..finetuning import trainer
        rendered = trainer.render(job)
        self.storage.put(trainer.config_uri(job), rendered["config_json"].encode())
        for m in rendered["manifests"]:
            m["metadata"].setdefault("annotations", {}).update({"console/run-dir": job.run_dir, "console/output-uri": job.output_uri})
            self._apply(m)
        self.calls.append(("submit", job.job_id))
        return f"{job.namespace}/{trainer.job_name(job)}"

    def _get(self, external_id: str) -> dict | None:
        ns, name = external_id.split("/", 1)
        r = self.client.get(self.path("TrainJob", ns, name), headers=self._headers())
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise KubeTrainingError(f"get TrainJob {external_id}: {r.status_code}")
        return r.json()

    @staticmethod
    def _gpus(obj: dict) -> int:
        t = obj.get("spec", {}).get("trainer", {})
        per = int(t.get("resourcesPerNode", {}).get("limits", {}).get("nvidia.com/gpu", 0) or 0)
        return per * int(t.get("numNodes", 1) or 1)

    def status(self, external_id: str) -> JobStatus:
        obj = self._get(external_id)
        if obj is None:
            return JobStatus("failed", message="TrainJob not found")
        st = obj.get("status") or {}
        conds = {c["type"]: c for c in st.get("conditions", []) or []}
        gpus = self._gpus(obj)
        susp = conds.get("Suspended")
        started = _ts(susp.get("lastTransitionTime")) if susp and susp.get("status") == "False" else None
        output = (obj["metadata"].get("annotations") or {}).get("console/output-uri")
        progress = {}
        ts = st.get("trainerStatus") or {}
        if ts.get("progressPercentage") is not None:
            progress["progress_percent"] = ts["progressPercentage"]
        for kind, state in (("Complete", "succeeded"), ("Failed", "failed")):
            c = conds.get(kind)
            if c and c.get("status") == "True":
                end = _ts(c.get("lastTransitionTime"))
                secs = int((end - started) * gpus) if started and end else 0
                return JobStatus(state, secs, artifact_uri=output if state == "succeeded" else None,
                                 message=c.get("message") if state == "failed" else None, started_at=started,
                                 finished_at=end, metrics=progress)
        if (susp and susp.get("status") == "True") or (obj["spec"].get("suspend") and not started):
            return JobStatus("queued", message=susp.get("message") if susp else None)
        return JobStatus("running", int((self.clock() - started) * gpus) if started else 0, started_at=started, metrics=progress)

    def _run_dir(self, external_id: str) -> str | None:
        obj = self._get(external_id)
        return (obj["metadata"].get("annotations") or {}).get("console/run-dir") if obj else None

    def _jsonl(self, uri: str) -> list[dict]:
        out = []
        for line in self.storage.read_lines(uri):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    def metrics(self, external_id: str) -> list[dict]:
        run_dir = self._run_dir(external_id)
        if not run_dir:
            return []
        out = []
        for row in self._jsonl(f"{run_dir}/trainer_log.jsonl"):
            row = {ALIASES.get(k, k): v for k, v in row.items()}
            if not isinstance(row.get("step"), int):
                continue
            point = {"step": row["step"]}
            for k in METRIC_KEYS:                  # numbers only: anything else the trainer wrote is dropped
                v = row.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    point[k] = v
            out.append(point)
        return out

    def submitted_at(self, external_id: str) -> float | None:
        """The TrainJob's creation time: it waits suspended in its Kueue LocalQueue until admitted."""
        obj = self._get(external_id)
        return _ts(obj["metadata"].get("creationTimestamp")) if obj else None

    def checkpoints(self, external_id: str) -> list[dict]:
        run_dir = self._run_dir(external_id)
        if not run_dir:
            return []
        out = []
        for row in self._jsonl(f"{run_dir}/checkpoints.jsonl"):
            uri = row.get("uri")
            if isinstance(row.get("step"), int) and isinstance(uri, str) and uri.startswith(run_dir + "/"):
                out.append({"step": row["step"], "uri": uri, "size_bytes": int(row.get("size_bytes") or 0),
                            "eval_loss": row.get("eval_loss") if isinstance(row.get("eval_loss"), (int, float)) else None})
        return out

    def logs(self, external_id: str):
        ns, name = external_id.split("/", 1)
        r = self.client.get(f"/api/v1/namespaces/{ns}/pods", params={"labelSelector": f"jobset.sigs.k8s.io/jobset-name={name}"},
                            headers=self._headers())
        if r.status_code != 200:
            return
        pods = sorted(p["metadata"]["name"] for p in r.json().get("items", []))
        if not pods:
            yield "waiting for the job to be admitted and its pods to start"
            return
        lr = self.client.get(f"/api/v1/namespaces/{ns}/pods/{pods[0]}/log", params={"container": "node", "tailLines": 2000},
                             headers=self._headers())
        if lr.status_code == 200:
            yield from (line for line in lr.text.splitlines() if line.strip())

    def cancel(self, external_id: str) -> None:
        ns, name = external_id.split("/", 1)
        self.calls.append(("cancel", external_id))
        r = self.client.delete(self.path("TrainJob", ns, name), params={"propagationPolicy": "Foreground"}, headers=self._headers())
        if r.status_code not in (200, 202, 404):
            raise KubeTrainingError(f"delete TrainJob {external_id}: {r.status_code}")
        for kind in ("Deployment", "Service", "NetworkPolicy"):
            self.client.delete(self.path(kind, ns, f"{name}-grader"), headers=self._headers())
