"""A2.2 Training templates and A2.4 Batch queues: manifests rendered from templates (Kubeflow Trainer TrainJob, KubeRay
RayJob) and Kueue objects (ClusterQueue, LocalQueue, ResourceFlavor, WorkloadPriorityClass); queued jobs respect
quota and priority ("done when" of A2.4). The real Kubernetes adapter is tested against a stub kube-apiserver.
"""
import json
from datetime import datetime, timezone

import httpx
import pytest
import yaml
from sqlalchemy import select

from app import models
from app.adapters import metering as mt
from app.db import SessionLocal
from app.products.workloads import kueue, templates as tpl
from app.products.workloads.adapters import kube

from .conftest import ADMIN, DEV
from .workloads_support import OPERATOR, RIVAL, VIEWER, Clock, lab, q, rival  # noqa: F401

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture()
def clock(client):
    c = Clock(T0)
    kube._instance = kube.MockKueueCluster(running_seconds=100, clock=c)
    mt._instance = mt.MockMetering(clock=c)
    return c


def job(client, project, name, gpus, priority="normal", template="pytorch-ddp", headers=DEV):
    body = {"name": name, "template": template, "priority_class": priority, "params": {"nodes": 1, "gpus_per_node": gpus}}
    return client.post("/v1/workloads/jobs", params=q(project), json=body, headers=headers)


def statuses(client, project, headers=DEV):
    return {j["name"]: j["status"] for j in client.get("/v1/workloads/jobs", params=q(project), headers=headers).json()["items"]}


# A2.2 templates

def test_catalogue_and_render_trainjob(client, lab):
    items = client.get("/v1/workloads/templates", params=q(lab), headers=DEV).json()["items"]
    assert {t["key"] for t in items} == {"pytorch-ddp", "pytorch-fsdp", "ray-train"}
    r = client.post("/v1/workloads/templates/pytorch-fsdp/render", params=q(lab), headers=DEV,
                    json={"name": "llm-pretrain", "params": {"nodes": 2, "gpus_per_node": 4}, "priority_class": "high"})
    assert r.status_code == 200, r.text
    body = r.json()
    m = yaml.safe_load(body["yaml"])
    assert m == body["manifest"] and body["gpus"] == 8
    assert m["apiVersion"] == "trainer.kubeflow.org/v1alpha1" and m["kind"] == "TrainJob"
    assert m["metadata"]["namespace"] == "ai-lab" and m["spec"]["suspend"] is True
    assert m["metadata"]["labels"]["kueue.x-k8s.io/queue-name"] == "default"
    assert m["metadata"]["labels"]["kueue.x-k8s.io/priority-class"] == "high"
    assert m["spec"]["runtimeRef"] == {"apiGroup": "trainer.kubeflow.org", "kind": "ClusterTrainingRuntime", "name": "torch-distributed"}
    assert m["spec"]["trainer"]["numNodes"] == 2 and m["spec"]["trainer"]["resourcesPerNode"]["limits"]["nvidia.com/gpu"] == 4
    assert {"name": "FSDP_SHARDING_STRATEGY", "value": "FULL_SHARD"} in m["spec"]["trainer"]["env"]
    assert "podSpecOverrides" not in m["spec"]                         # Trainer v2.0.0 only
    [patch] = m["spec"]["runtimePatches"]                              # Trainer v2.4.0
    assert patch["manager"] == "console.platform.example/templates"
    [rjob] = patch["trainingRuntimeSpec"]["template"]["spec"]["replicatedJobs"]
    assert rjob["name"] == "node"
    assert rjob["template"]["spec"]["template"]["spec"]["nodeSelector"] == {"nvidia.com/gpu.product": "NVIDIA-H200"}
    assert client.post("/v1/workloads/templates/nope/render", params=q(lab), json={}, headers=DEV).status_code == 404
    bad = client.post("/v1/workloads/templates/pytorch-ddp/render", params=q(lab), json={"params": {"env": {"A": "1"}}}, headers=DEV)
    assert bad.status_code == 422                                     # no free-form fields (env values could hold secrets)


def test_render_rayjob():
    p = tpl.params_for("ray-train", {"nodes": 3, "gpus_per_node": 2}, job_id="j1", name="ray1", namespace="ns", queue="default",
                       priority_class="low", gpu_type="H100")
    m = tpl.render("ray-train", p)
    assert m["apiVersion"] == "ray.io/v1" and m["kind"] == "RayJob" and m["spec"]["entrypoint"] == "python /workspace/train_ray.py"
    workers = m["spec"]["rayClusterSpec"]["workerGroupSpecs"][0]
    assert workers["replicas"] == 3 and workers["template"]["spec"]["containers"][0]["resources"]["requests"]["nvidia.com/gpu"] == 2
    assert tpl.gpus_of(m) == 6                                        # the head has no GPU
    assert m["spec"]["shutdownAfterJobFinishes"] is True


def test_validation_checks_crd_shape():
    p = tpl.params_for("pytorch-ddp", {}, job_id="j", name="n", namespace="ns", queue="default", priority_class="normal",
                       gpu_type="H200")
    m = tpl.render("pytorch-ddp", p)
    del m["spec"]["trainer"]["numNodes"]
    with pytest.raises(tpl.TemplateError, match="spec.trainer.numNodes"):
        tpl.validate(m)
    with pytest.raises(tpl.TemplateError, match="apiVersion"):
        tpl.validate({**m, "apiVersion": "kubeflow.org/v1"})
    cq = kueue.render("p1", "ns", "H200", 8)[1]
    cq["spec"]["resourceGroups"][0]["flavors"][0]["resources"][0].pop("nominalQuota")
    with pytest.raises(tpl.TemplateError, match="nominalQuota"):
        tpl.validate(cq)
    with pytest.raises(tpl.TemplateError):
        tpl.params_for("pytorch-ddp", {"command": "python x.py"}, job_id="j", name="n", namespace="ns", queue="q",
                       priority_class="normal", gpu_type="H200")


# A2.4 queues

def test_kueue_manifests_from_tenant_settings(client, lab):
    r = client.put("/v1/workloads/queue", params=q(lab), json={"gpu_quota": 8}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["gpu_quota"] == 8 and r.json()["borrowing"] is False
    text = client.get("/v1/workloads/queue/manifests", params=q(lab), headers=DEV).text
    docs = list(yaml.safe_load_all(text))
    kinds = [d["kind"] for d in docs]
    assert kinds == ["ResourceFlavor", "ClusterQueue", "LocalQueue"] + ["WorkloadPriorityClass"] * 3
    assert all(d["apiVersion"] == "kueue.x-k8s.io/v1beta1" for d in docs)
    flavor, cq, lq = docs[:3]
    assert flavor["metadata"]["name"] == "gpu-h200" and flavor["spec"]["nodeLabels"] == {"nvidia.com/gpu.product": "NVIDIA-H200"}
    assert flavor["spec"]["tolerations"] == [{"key": "nvidia.com/gpu", "operator": "Exists", "effect": "NoSchedule"}]
    # In the gpu-pool cohort: lends all its idle quota, never borrows, reclaims what it lent.
    assert cq["spec"]["cohort"] == "gpu-pool"
    assert cq["spec"]["preemption"] == {"withinClusterQueue": "Never", "reclaimWithinCohort": "Any"}
    res = {r["name"]: r for r in cq["spec"]["resourceGroups"][0]["flavors"][0]["resources"]}
    assert res["nvidia.com/gpu"] == {"name": "nvidia.com/gpu", "nominalQuota": 8, "borrowingLimit": 0, "lendingLimit": 8}
    assert res["cpu"]["lendingLimit"] == res["cpu"]["nominalQuota"] == 128 and res["memory"]["borrowingLimit"] == 0
    assert cq["spec"]["namespaceSelector"]["matchLabels"] == {"kubernetes.io/metadata.name": "ai-lab"}
    assert lq["metadata"]["namespace"] == "ai-lab" and lq["spec"]["clusterQueue"] == cq["metadata"]["name"]
    assert {d["metadata"]["name"]: d["value"] for d in docs[3:]} == {"low": 100, "normal": 1000, "high": 10000}
    applied = [ref for _, ref in kube.get_jobs().applied]
    assert f"ClusterQueue//{cq['metadata']['name']}" in applied and "LocalQueue/ai-lab/default" in applied


def test_queue_quota_limits(client, lab):
    assert client.put("/v1/workloads/queue", params=q(lab), json={"gpu_quota": 32}, headers=ADMIN).status_code == 403
    assert client.put("/v1/workloads/queue", params=q(lab), json={"gpu_quota": 4}, headers=DEV).status_code == 403
    client.put("/v1/workloads/queue", params=q(lab), json={"gpu_quota": 8}, headers=ADMIN)
    r = client.post("/v1/workloads/jobs", params=q(lab), headers=DEV,
                    json={"name": "huge", "template": "pytorch-ddp", "params": {"nodes": 2, "gpus_per_node": 8}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "exceeds_queue_quota"
    assert job(client, lab, "viewer-job", 1, headers=VIEWER).status_code == 403


def test_queued_jobs_respect_quota_and_priority(client, lab, clock):
    """A2.4 done when: queued jobs respect quota and priority (no borrowing, BestEffortFIFO)."""
    client.put("/v1/workloads/queue", params=q(lab), json={"gpu_quota": 8}, headers=ADMIN)
    assert job(client, lab, "a-full", 8).json()["status"] == "running"     # takes the whole quota
    clock.t += 1
    assert job(client, lab, "b-low", 4, "low").json()["status"] == "queued"
    clock.t += 1
    assert job(client, lab, "c-high", 4, "high").json()["status"] == "queued"
    clock.t += 1
    assert job(client, lab, "d-normal", 8, "normal").json()["status"] == "queued"
    assert client.get("/v1/workloads/queue", params=q(lab), headers=DEV).json()["gpus_admitted"] == 8
    clock.t = T0 + 100                       # a-full finishes; high (4) is admitted first, normal (8) no longer fits,
    s = statuses(client, lab)                # low (4) fits in what is left and is not blocked by it
    assert s == {"a-full": "succeeded", "c-high": "running", "b-low": "running", "d-normal": "queued"}
    assert client.get("/v1/workloads/queue", params=q(lab), headers=DEV).json()["gpus_admitted"] == 8
    clock.t = T0 + 200
    assert statuses(client, lab) == {"a-full": "succeeded", "c-high": "succeeded", "b-low": "succeeded", "d-normal": "running"}
    clock.t = T0 + 300
    assert set(statuses(client, lab).values()) == {"succeeded"}


def test_cancel_frees_quota_and_usage_is_reported(client, lab, clock):
    client.put("/v1/workloads/queue", params=q(lab), json={"gpu_quota": 8}, headers=ADMIN)
    first = job(client, lab, "first", 8).json()
    second = job(client, lab, "second", 8).json()
    assert second["status"] == "queued"
    clock.t += 40
    r = client.post(f"/v1/workloads/jobs/{first['id']}/cancel", params=q(lab), headers=DEV)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert client.get(f"/v1/workloads/jobs/{second['id']}", params=q(lab), headers=DEV).json()["status"] == "running"
    clock.t += 100
    lines = [l for l in mt.get_metering().compute_usage(lab["organisation_id"], datetime(2026, 12, 1, tzinfo=timezone.utc),
                                                        datetime(2026, 12, 31, tzinfo=timezone.utc)).lines if l.service_key == "jobs"]
    assert sorted((l.resource_id, l.quantity, l.sku) for l in lines) == sorted(
        [(first["id"], 40 * 8, "gpu.H200.jobs"), (second["id"], 100 * 8, "gpu.H200.jobs")])
    manifest = client.get(f"/v1/workloads/jobs/{second['id']}/manifest", params=q(lab), headers=DEV).text
    assert yaml.safe_load(manifest)["metadata"]["labels"]["console/job-id"] == second["id"]


def test_tenant_isolation(client, lab, rival, clock):
    mine = job(client, lab, "mine", 2).json()
    theirs = job(client, rival, "theirs", 2, headers=RIVAL).json()
    assert client.get(f"/v1/workloads/jobs/{mine['id']}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(f"/v1/workloads/jobs/{theirs['id']}", params=q(lab), headers=DEV).status_code == 404
    assert client.post(f"/v1/workloads/jobs/{mine['id']}/cancel", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get("/v1/workloads/jobs", params=q(lab), headers=RIVAL).status_code == 404
    assert client.get("/v1/workloads/queue", params=q(lab), headers=RIVAL).status_code == 404
    assert list(statuses(client, rival, RIVAL)) == ["theirs"]
    # Each tenant has its own ClusterQueue, limited to its own namespace
    with SessionLocal() as db:
        from app.products.workloads.tables import QueueSettings
        rows = {s.organisation_id: s.namespace for s in db.scalars(select(QueueSettings))}
    assert rows == {lab["organisation_id"]: "ai-lab", rival["organisation_id"]: "lab"}


def test_needs_a_kubernetes_cluster(client, lab):
    p = client.post("/v1/projects", json={"name": "no-compute", "services": ["jobs"]}, headers=ADMIN).json()
    r = client.post("/v1/workloads/jobs", params=q(p), json={"name": "x1", "template": "pytorch-ddp"}, headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_cluster"


def test_admission_rule():
    P = kueue.Pending
    assert kueue.admit(8, 0, [P("a", 4, 100, 1), P("b", 8, 1000, 2), P("c", 4, 10000, 3)]) == ["c", "a"]
    assert kueue.admit(8, 8, [P("a", 1, 100, 1)]) == []
    assert kueue.admit(8, 0, [P("a", 4, 100, 2), P("b", 4, 100, 1)]) == ["b", "a"]     # FIFO within a priority


# The real Kubernetes adapter against a stub kube-apiserver

def test_kube_adapter_server_side_apply_status_and_delete():
    seen = []
    trainjob_status = {"spec": {"suspend": False}, "status": {"conditions": [{"type": "Complete", "status": "True", "message": "done"}]}}
    rayjob_status = {"spec": {"suspend": True}, "status": {"jobDeploymentStatus": "Suspended"}}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "PATCH":
            return httpx.Response(201, json=json.loads(request.content))
        if request.method == "GET":
            return httpx.Response(200, json=trainjob_status if "trainjobs" in request.url.path else rayjob_status)
        return httpx.Response(200, json={"status": "Success"})

    a = kube.KubeJobAdapter("https://kube.test", token=lambda: "sa-token",
                            client=httpx.Client(base_url="https://kube.test", transport=httpx.MockTransport(handler)))
    p = tpl.params_for("pytorch-ddp", {}, job_id="j1", name="train1", namespace="ai-lab", queue="default",
                       priority_class="normal", gpu_type="H200")
    ext = a.apply("c1", tpl.render("pytorch-ddp", p))
    req = seen[-1]
    assert req.method == "PATCH" and req.url.path == "/apis/trainer.kubeflow.org/v1alpha1/namespaces/ai-lab/trainjobs/train1"
    assert req.headers["content-type"] == "application/apply-patch+yaml" and req.url.params["fieldManager"] == "console"
    assert req.headers["authorization"] == "Bearer sa-token"
    for d in kueue.render("p1", "ai-lab", "H200", 8):
        a.apply("c1", d)
    paths = [r.url.path for r in seen if r.method == "PATCH"]
    assert "/apis/kueue.x-k8s.io/v1beta1/clusterqueues/cq-p1" in paths
    assert "/apis/kueue.x-k8s.io/v1beta1/namespaces/ai-lab/localqueues/default" in paths
    assert "/apis/kueue.x-k8s.io/v1beta1/workloadpriorityclasses/high" in paths
    assert a.status("c1", ext).state == "succeeded"
    rp = tpl.params_for("ray-train", {}, job_id="j2", name="ray1", namespace="ai-lab", queue="default",
                        priority_class="normal", gpu_type="H200")
    rext = a.apply("c1", tpl.render("ray-train", rp))
    assert a.status("c1", rext).state == "queued"
    a.delete("c1", ext)
    assert seen[-1].method == "DELETE" and seen[-1].url.path.endswith("/trainjobs/train1")
