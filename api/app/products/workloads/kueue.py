"""Batch queues (A2.4): the project's Kueue objects and the admission rule they give.

Each project gets one ClusterQueue and one LocalQueue in its namespace. Three WorkloadPriorityClasses are shared by
every tenant. The ClusterQueue joins the platform cohort `gpu-pool` (deploy/components/platform-config/manifests/
kueue.yaml) with its GPU quota as `nominalQuota`, `borrowingLimit: 0` (the tenant never runs beyond what it pays
for), `lendingLimit` = its quota (idle quota is lent to the `spare-capacity` queue for batch and Background work) and
`reclaimWithinCohort: Any` (lent capacity is taken back by preempting the borrower). The ResourceFlavor is the same
object platform-config defines (`gpu-<type>`, node label and GPU toleration), so borrowing matches by flavor name.

Fields checked at kubernetes-sigs/kueue@v0.17.8 apis/kueue/v1beta1/clusterqueue_types.go: cohort :79,
nominalQuota :235, borrowingLimit :247, lendingLimit :259, reclaimWithinCohort :483, withinClusterQueue :504.

`render` produces real kueue.x-k8s.io/v1beta1 manifests (served, deprecated, at Kueue 0.17.8). `admit` is the
admission rule those manifests give a tenant's own workloads (BestEffortFIFO, no borrowing, no preemption within the
queue): pending workloads are taken in priority order, then by submission time, and each is admitted if it fits in
what is left of the quota; one that does not fit does not block smaller ones behind it. The mock job system
(adapters/kube.py) uses `admit` to play Kueue.
"""
from dataclasses import dataclass

from .templates import GPU_LABEL, GPU_PRODUCTS, GPU_RESOURCE, GPU_TOLERATION, validate

API = "kueue.x-k8s.io/v1beta1"
PRIORITY_CLASSES = {"low": 100, "normal": 1000, "high": 10000}
DEFAULT_PRIORITY = "normal"
CPU_PER_GPU, MEM_GI_PER_GPU = 16, 160        # CPU and memory quota that come with each GPU of quota
COHORT = "gpu-pool"                          # platform-config: the cohort spare-capacity borrows from


def short(project_id: str) -> str:
    return project_id.replace("-", "")[:12]


def cluster_queue_name(project_id: str) -> str:
    return f"cq-{short(project_id)}"


LOCAL_QUEUE = "default"


def flavor_name(gpu_type: str) -> str:
    return f"gpu-{gpu_type.lower()}"


def _quota(name: str, amount) -> dict:
    """A tenant's quota for one resource: all of it lendable, nothing borrowable."""
    return {"name": name, "nominalQuota": amount, "borrowingLimit": 0, "lendingLimit": amount}


def render(project_id: str, namespace: str, gpu_type: str, gpu_quota: int) -> list[dict]:
    flavor = flavor_name(gpu_type)
    docs = [
        {"apiVersion": API, "kind": "ResourceFlavor", "metadata": {"name": flavor},
         "spec": {"nodeLabels": {GPU_LABEL: GPU_PRODUCTS.get(gpu_type, gpu_type)}, "tolerations": [dict(GPU_TOLERATION)]}},
        {"apiVersion": API, "kind": "ClusterQueue",
         "metadata": {"name": cluster_queue_name(project_id), "labels": {"console/project-id": project_id}},
         "spec": {
             # Only this project's namespace may use the queue. In the cohort it lends its idle quota and never borrows.
             "cohort": COHORT,
             "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": namespace}},
             "queueingStrategy": "BestEffortFIFO",
             "preemption": {"withinClusterQueue": "Never", "reclaimWithinCohort": "Any"},
             "resourceGroups": [{
                 "coveredResources": ["cpu", "memory", GPU_RESOURCE],
                 "flavors": [{"name": flavor, "resources": [
                     _quota("cpu", gpu_quota * CPU_PER_GPU),
                     _quota("memory", f"{gpu_quota * MEM_GI_PER_GPU}Gi"),
                     _quota(GPU_RESOURCE, gpu_quota)]}],
             }],
         }},
        {"apiVersion": API, "kind": "LocalQueue", "metadata": {"name": LOCAL_QUEUE, "namespace": namespace},
         "spec": {"clusterQueue": cluster_queue_name(project_id)}},
    ]
    docs += [{"apiVersion": API, "kind": "WorkloadPriorityClass", "metadata": {"name": name}, "value": value,
              "description": f"{name} priority for batch jobs"} for name, value in PRIORITY_CLASSES.items()]
    for d in docs:
        validate(d)
    return docs


@dataclass
class Pending:
    key: str
    gpus: int
    priority: int
    submitted: float


def admit(quota: int, in_use: int, pending: list[Pending]) -> list[str]:
    """Keys of the workloads admitted now, in admission order."""
    admitted, free = [], quota - in_use
    for w in sorted(pending, key=lambda w: (-w.priority, w.submitted, w.key)):
        if w.gpus <= free:
            admitted.append(w.key)
            free -= w.gpus
    return admitted
