"""Platform deploy manifests checked against the upstream releases they are pinned to (docs/ARCHITECTURE-EVIDENCE.md).

These read the files in deploy/ directly; helm is not needed. Upstream line references are in the files themselves.
"""
import pathlib

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
APPS = yaml.safe_load((ROOT / "deploy/argocd/platform-apps/values.yaml").read_text())["components"]


def _values(component: str) -> dict:
    return yaml.safe_load((ROOT / f"deploy/components/{component}/values.yaml").read_text())


def _platform_config(kind: str) -> list[dict]:
    docs = yaml.safe_load_all((ROOT / "deploy/components/platform-config/manifests/kueue.yaml").read_text())
    return [d for d in docs if d and d["kind"] == kind]


# ---------------------------------------------------------------- 1. training and Ray admission

def test_kueue_is_pinned_to_a_release_that_admits_trainjobs_with_runtime_patches():
    # v0.14-v0.16 write podTemplateOverrides (Trainer API v2.1.0); v0.17+ write runtimePatches (Trainer >= v2.2.0).
    major, minor, _ = (int(x) for x in APPS["kueue"]["chart"]["version"].split("."))
    assert (major, minor) >= (0, 17) and (major, minor) < (0, 21)       # 0.21 drops v1beta1, which the console writes
    assert APPS["kueue"]["chart"]["version"] == "0.17.8"
    assert APPS["kubeflow-trainer"]["chart"] == {"repoURL": "ghcr.io/kubeflow/charts", "name": "kubeflow-trainer",
                                                 "version": "2.4.0"}
    assert APPS["kuberay-operator"]["chart"]["name"] == "kuberay-operator"
    assert APPS["kuberay-operator"]["chart"]["version"] == "1.6.2"
    for env in ("dev", "staging", "prod"):
        enabled = yaml.safe_load((ROOT / f"deploy/environments/{env}/blueprint.yaml").read_text())["enabled"]
        assert {"kueue", "kubeflow-trainer", "kuberay-operator"} <= set(enabled), env


def test_kueue_enables_trainjob_and_rayjob_integrations():
    cfg = yaml.safe_load(_values("kueue")["managerConfig"]["controllerManagerConfigYaml"])
    frameworks = cfg["integrations"]["frameworks"]
    assert "trainer.kubeflow.org/trainjob" in frameworks and "ray.io/rayjob" in frameworks
    assert "kubeflow.org/pytorchjob" not in frameworks                   # training-operator v1 is not deployed
    assert "jobset.x-k8s.io/jobset" in frameworks                       # JobSet comes with the Trainer chart
    trainer = _values("kubeflow-trainer")
    assert trainer["jobset"]["install"] is True and trainer["runtimes"]["torchDistributed"]["enabled"] is True


def test_spare_capacity_can_borrow_from_the_cohort():
    [cohort] = _platform_config("Cohort")
    assert cohort["metadata"]["name"] == "gpu-pool" and cohort["apiVersion"] == "kueue.x-k8s.io/v1beta1"
    [spare] = _platform_config("ClusterQueue")
    assert spare["spec"]["cohort"] == "gpu-pool"
    for flavor in spare["spec"]["resourceGroups"][0]["flavors"]:
        for r in flavor["resources"]:
            assert r["nominalQuota"] == 0 and r["lendingLimit"] == 0 and "borrowingLimit" not in r   # borrows freely
    # Same flavor names as the console's tenant queues, so borrowing matches by flavor.
    from app.products.workloads import kueue
    flavors = {f["metadata"]["name"] for f in _platform_config("ResourceFlavor")}
    assert {kueue.flavor_name(t) for t in ("H100", "H200", "B200", "L40S")} == flavors
    assert {f["name"] for f in spare["spec"]["resourceGroups"][0]["flavors"]} == flavors
    tenant_cq = kueue.render("p1", "ns", "H200", 8)[1]
    assert tenant_cq["spec"]["cohort"] == cohort["metadata"]["name"]
    gpu = tenant_cq["spec"]["resourceGroups"][0]["flavors"][0]["resources"][2]
    assert gpu["lendingLimit"] == 8 and gpu["borrowingLimit"] == 0     # the lender spare-capacity needs
