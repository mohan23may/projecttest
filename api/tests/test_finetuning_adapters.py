"""Real adapters for fine-tuning against httpx.MockTransport, with response shapes recorded from the APIs:
the Kubeflow Trainer v2 TrainJob adapter (TRAINING_ADAPTER=k8s), vLLM runtime LoRA loading, and the Hugging Face Hub
weights source."""
import json
from datetime import datetime, timezone

import httpx
import pytest

from app.adapters.serving import LoraLimitError, MockServing, VllmLoraAdmin
from app.adapters.storage import MockStorage
from app.adapters.training import TrainingJobSpec
from app.adapters.training_k8s import KubeTraining
from app.adapters.weights import HubSource, SourceError
from app.finetuning import hyperparams as hpm, methods

RUN = "s3://console-artifacts/org-1/proj-1/jobs/j1"
NOW = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc).timestamp()


def spec(objective="sft", method="lora", gpus=8, nodes=1, reward=None):
    s = methods.BASE_MODELS["llama-3.1-8b-instruct"]
    return TrainingJobSpec("org-1", "proj-1", "11111111-2222-4333-8444-555555555555", s.hf_id,
                           "s3://console-datasets/org-1/proj-1/datasets/d.jsonl", method, hpm.defaults(objective, method, s),
                           "H100", gpus, f"{RUN}/adapter", objective=objective, num_nodes=nodes, total_steps=100,
                           namespace="team-a", queue="default", template=s.template, run_dir=RUN, reward=reward)


def trainjob(conditions, suspend=True, gpus=8, nodes=1, progress=None):
    """A TrainJob as the API server returns it (trainer.kubeflow.org/v1alpha1)."""
    status = {"conditions": conditions, "jobsStatus": [{"name": "node", "ready": 0, "succeeded": 0, "failed": 0, "active": nodes, "suspended": 0}]}
    if progress is not None:
        status["trainerStatus"] = {"progressPercentage": progress, "estimatedRemainingSeconds": 600}
    return {"apiVersion": "trainer.kubeflow.org/v1alpha1", "kind": "TrainJob",
            "metadata": {"name": "ft-1111111122224333", "namespace": "team-a", "creationTimestamp": "2026-12-01T00:00:00Z",
                         "annotations": {"console/run-dir": RUN, "console/output-uri": f"{RUN}/adapter"}},
            "spec": {"suspend": suspend, "runtimeRef": {"name": "torch-distributed"},
                     "trainer": {"numNodes": nodes, "resourcesPerNode": {"limits": {"nvidia.com/gpu": gpus // nodes}}}},
            "status": status}


def cond(t, status, when, reason="", message=""):
    return {"type": t, "status": status, "lastTransitionTime": when, "reason": reason, "message": message}


class Kube:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.objects: dict[str, dict] = {}
        self.pods: list[str] = []
        self.log = ""

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        assert req.headers["authorization"] == "Bearer sa-token"
        p = req.url.path
        if req.method == "PATCH":
            assert req.headers["content-type"] == "application/apply-patch+yaml" and req.url.params["fieldManager"] == "console"
            body = json.loads(req.content)
            self.objects[p] = body
            return httpx.Response(201, json=body)
        if req.method == "GET" and p.endswith("/pods"):
            return httpx.Response(200, json={"kind": "PodList", "items": [{"metadata": {"name": n}} for n in self.pods]})
        if req.method == "GET" and p.endswith("/log"):
            return httpx.Response(200, text=self.log)
        if req.method == "GET":
            return httpx.Response(200, json=self.objects[p]) if p in self.objects else httpx.Response(404, json={"kind": "Status"})
        if req.method == "DELETE":
            return httpx.Response(200 if self.objects.pop(p, None) else 404, json={"kind": "Status"})
        return httpx.Response(405)


@pytest.fixture()
def kube():
    k = Kube()
    storage = MockStorage()
    a = KubeTraining("https://kube.test", token=lambda: "sa-token", storage=storage, clock=lambda: NOW,
                     client=httpx.Client(base_url="https://kube.test", transport=httpx.MockTransport(k.handler)))
    return k, a, storage


TJ = "/apis/trainer.kubeflow.org/v1alpha1/namespaces/team-a/trainjobs/ft-1111111122224333"


def test_submit_writes_config_and_applies_a_suspended_trainjob(kube):
    k, a, storage = kube
    ext = a.submit(spec(gpus=16, nodes=2, method="full"))
    assert ext == "team-a/ft-1111111122224333"
    cfg = json.loads(storage.read_bytes(f"{RUN}/config.json"))
    assert cfg["framework"] == "llamafactory" and cfg["trainer"]["deepspeed"].endswith("ds_z3_config.json")
    tj = k.objects[TJ]
    assert tj["spec"]["suspend"] is True and tj["spec"]["trainer"]["numNodes"] == 2
    assert tj["spec"]["trainer"]["resourcesPerNode"]["limits"]["nvidia.com/gpu"] == 8
    assert tj["spec"]["trainer"]["args"] == ["--config-uri", f"{RUN}/config.json"]
    assert tj["metadata"]["labels"]["kueue.x-k8s.io/queue-name"] == "default"
    assert tj["metadata"]["annotations"]["console/run-dir"] == RUN
    assert "sa-token" not in json.dumps(tj) and all("value" not in e or "KEY" not in e["name"] for e in tj["spec"]["trainer"]["env"])


def test_submit_applies_grader_objects_for_a_container_grader(kube):
    k, a, _ = kube
    reward = {"graders": [{"type": "container", "weight": 1.0, "name": "g", "image": "r.example/g@sha256:" + "a" * 64,
                           "timeout_seconds": 10}], "aggregate": "weighted_mean"}
    a.submit(spec(objective="rft", gpus=2, reward=reward))
    paths = [r.url.path for r in k.requests if r.method == "PATCH"]
    assert paths == ["/apis/apps/v1/namespaces/team-a/deployments/ft-1111111122224333-grader",
                     "/api/v1/namespaces/team-a/services/ft-1111111122224333-grader",
                     "/apis/networking.k8s.io/v1/namespaces/team-a/networkpolicies/ft-1111111122224333-grader", TJ]
    a.cancel("team-a/ft-1111111122224333")
    deleted = [r.url.path for r in k.requests if r.method == "DELETE"]
    assert deleted[0] == TJ and len(deleted) == 4


def test_status_from_trainjob_conditions(kube):
    k, a, _ = kube
    ext = "team-a/ft-1111111122224333"
    assert a.status(ext).state == "failed"                                  # not there
    k.objects[TJ] = trainjob([cond("Suspended", "True", "2026-12-01T00:00:05Z", "Suspended", "Kueue: waiting for quota")])
    st = a.status(ext)
    assert st.state == "queued" and "quota" in st.message
    k.objects[TJ] = trainjob([cond("Suspended", "False", "2026-12-01T01:00:00Z", "Resumed")], suspend=False, progress=40)
    st = a.status(ext)
    assert st.state == "running" and st.started_at == NOW - 3600
    assert st.metrics == {"progress_percent": 40} and st.gpu_seconds == 3600 * 8
    k.objects[TJ] = trainjob([cond("Suspended", "False", "2026-12-01T00:00:00Z", "Resumed"),
                              cond("Complete", "True", "2026-12-01T01:00:00Z", "JobSetCompleted")], suspend=False)
    st = a.status(ext)
    assert st.state == "succeeded" and st.gpu_seconds == 3600 * 8 and st.artifact_uri == f"{RUN}/adapter"
    k.objects[TJ] = trainjob([cond("Suspended", "False", "2026-12-01T00:00:00Z", "Resumed"),
                              cond("Failed", "True", "2026-12-01T00:30:00Z", "JobSetFailed", "node-0 OOMKilled")], suspend=False)
    st = a.status(ext)
    assert st.state == "failed" and st.message == "node-0 OOMKilled" and st.gpu_seconds == 1800 * 8 and st.artifact_uri is None


def test_metrics_checkpoints_and_logs(kube):
    k, a, storage = kube
    ext = "team-a/ft-1111111122224333"
    k.objects[TJ] = trainjob([cond("Suspended", "False", "2026-12-01T00:00:00Z", "Resumed")], suspend=False)
    storage.put(f"{RUN}/trainer_log.jsonl", b"\n".join(json.dumps(x).encode() for x in [
        {"current_steps": 10, "total_steps": 100, "loss": 1.2, "lr": 1e-4, "epoch": 0.1, "percentage": 10, "elapsed_time": "0:01:00"},
        {"step": 20, "loss": 1.0, "eval_loss": 1.1, "learning_rate": 9e-5, "rewards/margins": 0.8, "note": "dropped"},
        {"step": "x"}, {"step": 30, "loss": True}]) + b"\nnot json")
    storage.put(f"{RUN}/checkpoints.jsonl", b"\n".join(json.dumps(x).encode() for x in [
        {"step": 20, "uri": f"{RUN}/checkpoints/checkpoint-20", "size_bytes": 1000, "eval_loss": 1.1},
        {"step": 40, "uri": "s3://elsewhere/checkpoint-40"}]))
    m = a.metrics(ext)
    assert m == [{"step": 10, "loss": 1.2, "learning_rate": 1e-4, "epoch": 0.1},
                 {"step": 20, "loss": 1.0, "eval_loss": 1.1, "learning_rate": 9e-5, "reward_margin": 0.8}, {"step": 30}]
    assert a.checkpoints(ext) == [{"step": 20, "uri": f"{RUN}/checkpoints/checkpoint-20", "size_bytes": 1000, "eval_loss": 1.1}]
    assert list(a.logs(ext)) == ["waiting for the job to be admitted and its pods to start"]
    k.pods = ["ft-1111111122224333-node-0-1-abcde", "ft-1111111122224333-node-0-0-xyz"]
    k.log = "loading model\n\n{'loss': 1.2}\n"
    assert list(a.logs(ext)) == ["loading model", "{'loss': 1.2}"]
    log_req = [r for r in k.requests if r.url.path.endswith("/log")][-1]
    assert log_req.url.path.endswith("ft-1111111122224333-node-0-0-xyz/log") and log_req.url.params["container"] == "node"
    pods_req = [r for r in k.requests if r.url.path.endswith("/pods")][-1]
    assert pods_req.url.params["labelSelector"] == "jobset.sigs.k8s.io/jobset-name=ft-1111111122224333"


# ---- vLLM runtime LoRA ----

def test_vllm_runtime_lora_load_unload_and_limit():
    loaded: dict[str, str] = {}
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path))
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [{"id": "base", "parent": None}] +
                                             [{"id": n, "root": p, "parent": "base"} for n, p in loaded.items()]})
        body = json.loads(req.content)
        if req.url.path == "/v1/load_lora_adapter":
            loaded[body["lora_name"]] = body["lora_path"]
            return httpx.Response(200, text=f"Success: LoRA adapter '{body['lora_name']}' added successfully.")
        if req.url.path == "/v1/unload_lora_adapter":
            return httpx.Response(200 if loaded.pop(body["lora_name"], None) else 404, text="ok")
        return httpx.Response(404)
    admin = VllmLoraAdmin(httpx.Client(base_url="http://vllm.test", transport=httpx.MockTransport(handler)), max_loras=2)
    admin.load("a", "s3://b/a")
    admin.load("b", "s3://b/b")
    admin.load("a", "s3://b/a2")                                    # reloading a held name does not count again
    with pytest.raises(LoraLimitError):
        admin.load("c", "s3://b/c")
    assert admin.loaded() == ["a", "b"]
    admin.unload("a")
    admin.load("c", "s3://b/c")
    assert sorted(admin.loaded()) == ["b", "c"] and ("POST", "/v1/unload_lora_adapter") in seen


def test_mock_serving_enforces_max_loras():
    from app.adapters.serving import EndpointSpec
    s = MockServing()
    s.max_loras = 2
    ext = s.create_endpoint(EndpointSpec("e", "o", "p", "n", "dedicated", "H100", 1, 1, 1, "vllm", "direct"))
    s.load_adapter(ext, "a", "u")
    s.load_adapter(ext, "b", "u")
    with pytest.raises(LoraLimitError):
        s.load_adapter(ext, "c", "u")
    s.unload_adapter(ext, "a")
    s.load_adapter(ext, "c", "u")
    assert sorted(s.loaded_adapters(ext)) == ["b", "c"]


# ---- Hugging Face Hub source ----

def test_hub_source_lists_with_lfs_hashes_and_reads():
    rev = "c" * 40

    def handler(req):
        assert req.headers.get("authorization") == "Bearer hf-test"
        if req.url.path == f"/api/models/acme/tiny/revision/{rev}":
            assert req.url.params["blobs"] == "true"
            return httpx.Response(200, json={"id": "acme/tiny", "sha": rev, "siblings": [
                {"rfilename": "config.json", "size": 120},
                {"rfilename": "model.safetensors", "size": 4096, "lfs": {"sha256": "d" * 64, "size": 4096, "pointerSize": 134}}]})
        if req.url.path == f"/acme/tiny/resolve/{rev}/config.json":
            return httpx.Response(200, content=b'{"architectures": ["LlamaForCausalLM"]}')
        if req.url.path.startswith("/api/models/acme/private"):
            return httpx.Response(401, json={"error": "Invalid credentials"})
        return httpx.Response(404)
    hub = HubSource(client=httpx.Client(base_url="https://hub.test", transport=httpx.MockTransport(handler)), token=lambda: "hf-test")
    files = hub.list_files("acme/tiny", rev)
    assert files == [{"path": "config.json", "size": 120, "sha256": None}, {"path": "model.safetensors", "size": 4096, "sha256": "d" * 64}]
    assert hub.read("acme/tiny", rev, "config.json").startswith(b'{"architectures"')
    assert hub.read("acme/tiny", rev, "missing.bin") is None
    with pytest.raises(SourceError):
        hub.list_files("acme/private", rev)
