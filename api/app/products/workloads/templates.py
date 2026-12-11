"""Training templates (A2.2): reference distributed training jobs rendered into real Kubernetes manifests.

Three templates:

- `pytorch-ddp` and `pytorch-fsdp`: a Kubeflow Trainer `TrainJob` (trainer.kubeflow.org/v1alpha1, Trainer v2.4.0) using
  the `torch-distributed` ClusterTrainingRuntime; torchrun is started by the runtime on every node.
- `ray-train`: a KubeRay `RayJob` (ray.io/v1) with a head group and one GPU worker group.

Every job carries Kueue's labels (`kueue.x-k8s.io/queue-name`, `kueue.x-k8s.io/priority-class`) so Kueue admits it
from the project's LocalQueue (A2.4), and is created suspended so nothing starts before admission.

`validate` checks the manifest against the CRD shape by field presence (the required fields of each CRD's OpenAPI
schema that this renderer relies on). It is not a full schema validation; a kube-apiserver with the CRDs installed
does that at apply time.
"""
import yaml

GPU_RESOURCE = "nvidia.com/gpu"
GPU_LABEL = "nvidia.com/gpu.product"       # set by NVIDIA GPU feature discovery
GPU_PRODUCTS = {"H200": "NVIDIA-H200", "H100": "NVIDIA-H100-80GB-HBM3", "B200": "NVIDIA-B200", "L40S": "NVIDIA-L40S"}
RUNTIME_PATCH_MANAGER = "console.platform.example/templates"   # owner of the console's TrainJob runtime patch
TRAINER_VERSION = "v2.4.0"                 # Kubeflow Trainer the TrainJob fields are checked against
GPU_TOLERATION = {"key": GPU_RESOURCE, "operator": "Exists", "effect": "NoSchedule"}

CATALOGUE = [
    {"key": "pytorch-ddp", "name": "PyTorch DDP", "kind": "TrainJob", "framework": "pytorch",
     "description": "Data-parallel training with torch.distributed (DDP) on Kubeflow Trainer",
     "defaults": {"image": "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime",
                  "command": ["python", "/workspace/train.py"], "nodes": 2, "gpus_per_node": 8}},
    {"key": "pytorch-fsdp", "name": "PyTorch FSDP", "kind": "TrainJob", "framework": "pytorch",
     "description": "Fully sharded data parallel training for models that do not fit on one GPU, on Kubeflow Trainer",
     "defaults": {"image": "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime",
                  "command": ["python", "/workspace/train_fsdp.py", "--fsdp-sharding", "FULL_SHARD"], "nodes": 2,
                  "gpus_per_node": 8}},
    {"key": "ray-train", "name": "Ray Train", "kind": "RayJob", "framework": "ray",
     "description": "Ray Train on a KubeRay cluster created for the job and removed when it ends",
     "defaults": {"image": "rayproject/ray:2.40.0-py311-gpu", "command": ["python", "/workspace/train_ray.py"],
                  "nodes": 2, "gpus_per_node": 8}},
]
BY_KEY = {t["key"]: t for t in CATALOGUE}


class TemplateError(ValueError):
    pass


def _labels(params: dict) -> dict:
    return {"app.kubernetes.io/managed-by": "console", "console/job-id": params["job_id"],
            "kueue.x-k8s.io/queue-name": params["queue"], "kueue.x-k8s.io/priority-class": params["priority_class"]}


def _resources(gpus: int, cpu_per_gpu: int = 12, mem_per_gpu_gi: int = 120) -> dict:
    n = max(gpus, 1)
    return {"limits": {GPU_RESOURCE: gpus, "cpu": cpu_per_gpu * n, "memory": f"{mem_per_gpu_gi * n}Gi"},
            "requests": {GPU_RESOURCE: gpus, "cpu": cpu_per_gpu * n, "memory": f"{mem_per_gpu_gi * n}Gi"}}


def _trainjob(t: dict, p: dict) -> dict:
    return {
        "apiVersion": "trainer.kubeflow.org/v1alpha1", "kind": "TrainJob",
        "metadata": {"name": p["name"], "namespace": p["namespace"], "labels": _labels(p)},
        "spec": {
            "suspend": True,
            "runtimeRef": {"apiGroup": "trainer.kubeflow.org", "kind": "ClusterTrainingRuntime", "name": "torch-distributed"},
            "trainer": {"image": p["image"], "command": list(p["command"]), "numNodes": p["nodes"],
                        "resourcesPerNode": _resources(p["gpus_per_node"]),
                        "env": [{"name": "NCCL_DEBUG", "value": "WARN"}]
                        + ([{"name": "FSDP_SHARDING_STRATEGY", "value": "FULL_SHARD"}] if t["key"] == "pytorch-fsdp" else [])},
            # Trainer v2.4.0 runtimePatches (kubeflow/trainer@v2.4.0 pkg/apis/trainer/v1alpha1/trainjob_types.go:124,
            # RuntimePatch :329-347, replicatedJobs :378, pod spec nodeSelector :494). podSpecOverrides existed only in
            # v2.0.0. The manager must be a domain-prefixed path and `node` must be a replicated job of the runtime
            # (pkg/runtime/framework/plugins/jobset/jobset.go:182, :187-192). Kueue adds its own entry (manager
            # kueue.x-k8s.io/manager) with the flavor's labels at admission.
            "runtimePatches": [{"manager": RUNTIME_PATCH_MANAGER, "trainingRuntimeSpec": {"template": {"spec": {
                "replicatedJobs": [{"name": "node", "template": {"spec": {"template": {"spec": {
                    "nodeSelector": {GPU_LABEL: GPU_PRODUCTS.get(p["gpu_type"], p["gpu_type"])}}}}}}]}}}}],
        },
    }


def _ray_pod(p: dict, gpus: int, role: str) -> dict:
    return {"spec": {"containers": [{"name": f"ray-{role}", "image": p["image"], "resources": _resources(gpus, 8, 64)}],
                     **({"nodeSelector": {GPU_LABEL: GPU_PRODUCTS.get(p["gpu_type"], p["gpu_type"])}} if gpus else {})}}


def _rayjob(t: dict, p: dict) -> dict:
    return {
        "apiVersion": "ray.io/v1", "kind": "RayJob",
        "metadata": {"name": p["name"], "namespace": p["namespace"], "labels": _labels(p)},
        "spec": {
            "suspend": True,
            "entrypoint": " ".join(p["command"]),
            "shutdownAfterJobFinishes": True, "ttlSecondsAfterFinished": 600,
            "rayClusterSpec": {
                "rayVersion": "2.40.0",
                "headGroupSpec": {"rayStartParams": {"dashboard-host": "0.0.0.0"}, "template": _ray_pod(p, 0, "head")},
                "workerGroupSpecs": [{"groupName": "gpu", "replicas": p["nodes"], "minReplicas": p["nodes"],
                                      "maxReplicas": p["nodes"], "rayStartParams": {},
                                      "template": _ray_pod(p, p["gpus_per_node"], "worker")}],
            },
        },
    }


def params_for(key: str, given: dict, *, job_id: str, name: str, namespace: str, queue: str, priority_class: str,
               gpu_type: str) -> dict:
    t = BY_KEY.get(key)
    if t is None:
        raise TemplateError(f"Unknown template {key}")
    p = {**t["defaults"], **{k: v for k, v in given.items() if v is not None}}
    if not isinstance(p["command"], list) or not all(isinstance(c, str) for c in p["command"]) or not p["command"]:
        raise TemplateError("command must be a non-empty list of strings")
    if not 1 <= int(p["nodes"]) <= 64 or not 1 <= int(p["gpus_per_node"]) <= 8:
        raise TemplateError("nodes must be 1-64 and gpus_per_node 1-8")
    return {**p, "nodes": int(p["nodes"]), "gpus_per_node": int(p["gpus_per_node"]), "job_id": job_id, "name": name,
            "namespace": namespace, "queue": queue, "priority_class": priority_class, "gpu_type": gpu_type}


def render(key: str, params: dict) -> dict:
    t = BY_KEY[key]
    manifest = _trainjob(t, params) if t["kind"] == "TrainJob" else _rayjob(t, params)
    validate(manifest)
    return manifest


def to_yaml(manifests: list[dict]) -> str:
    return yaml.safe_dump_all(manifests, sort_keys=False)


# Required fields per kind (dotted paths; `[]` means every item of a list). Taken from the CRDs' OpenAPI schemas:
# Kubeflow Trainer v2 TrainJob, KubeRay RayJob v1, Kueue v1beta1.
REQUIRED = {
    "TrainJob": ["apiVersion", "kind", "metadata.name", "metadata.namespace", "spec.runtimeRef.name",
                 "spec.trainer.image", "spec.trainer.numNodes", "spec.trainer.resourcesPerNode"],
    "RayJob": ["apiVersion", "kind", "metadata.name", "metadata.namespace", "spec.entrypoint",
               "spec.rayClusterSpec.headGroupSpec.template.spec.containers",
               "spec.rayClusterSpec.workerGroupSpecs[].groupName",
               "spec.rayClusterSpec.workerGroupSpecs[].template.spec.containers"],
    "ResourceFlavor": ["apiVersion", "kind", "metadata.name"],
    "ClusterQueue": ["apiVersion", "kind", "metadata.name", "spec.resourceGroups[].coveredResources",
                     "spec.resourceGroups[].flavors[].name", "spec.resourceGroups[].flavors[].resources[].name",
                     "spec.resourceGroups[].flavors[].resources[].nominalQuota"],
    "LocalQueue": ["apiVersion", "kind", "metadata.name", "metadata.namespace", "spec.clusterQueue"],
    "WorkloadPriorityClass": ["apiVersion", "kind", "metadata.name", "value"],
}
API_VERSIONS = {"TrainJob": "trainer.kubeflow.org/v1alpha1", "RayJob": "ray.io/v1", "ResourceFlavor": "kueue.x-k8s.io/v1beta1",
                "ClusterQueue": "kueue.x-k8s.io/v1beta1", "LocalQueue": "kueue.x-k8s.io/v1beta1",
                "WorkloadPriorityClass": "kueue.x-k8s.io/v1beta1"}


def _present(obj, parts: list[str]) -> bool:
    if not parts:
        return obj not in (None, "", [], {})
    head, rest = parts[0], parts[1:]
    if head.endswith("[]"):
        items = obj.get(head[:-2]) if isinstance(obj, dict) else None
        return isinstance(items, list) and bool(items) and all(_present(i, rest) for i in items)
    return isinstance(obj, dict) and head in obj and _present(obj[head], rest)


def validate(manifest: dict) -> None:
    kind = manifest.get("kind")
    if kind not in REQUIRED:
        raise TemplateError(f"Unknown kind {kind}")
    if manifest.get("apiVersion") != API_VERSIONS[kind]:
        raise TemplateError(f"{kind} must have apiVersion {API_VERSIONS[kind]}")
    missing = [path for path in REQUIRED[kind] if not _present(manifest, path.split("."))]
    if missing:
        raise TemplateError(f"{kind} is missing {', '.join(missing)}")


def gpus_of(manifest: dict) -> int:
    """GPUs the job asks for in total: what Kueue charges against the ClusterQueue's nvidia.com/gpu quota."""
    spec = manifest["spec"]
    if manifest["kind"] == "TrainJob":
        return spec["trainer"]["numNodes"] * spec["trainer"]["resourcesPerNode"]["requests"].get(GPU_RESOURCE, 0)
    total = 0
    cluster = spec["rayClusterSpec"]
    groups = [(1, cluster["headGroupSpec"])] + [(g["replicas"], g) for g in cluster["workerGroupSpecs"]]
    for replicas, g in groups:
        for c in g["template"]["spec"]["containers"]:
            total += replicas * c.get("resources", {}).get("requests", {}).get(GPU_RESOURCE, 0)
    return total
