"""SDK against the real API in-process (programme work package C.10; "done when a customer automates a full deployment
from code"). Mock adapters throughout; tenant-isolation checks use a second organisation."""
import pytest

from aicloud import AuthenticationError, Conflict, NotFound, PermissionDenied, ValidationError, errors

LLAMA = "llama-3.1-8b-instruct"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_full_deployment_from_code(world, sdk, http, client_for):
    """C.10 done-when: project -> endpoint with a deployed model version -> API key -> OpenAI-format chat."""
    p = world["project"]
    assert sdk.projects.find("sdk-demo")["id"] == p["id"] and sdk.projects.get(p["id"])["status"] == "active"
    version = sdk.models.find(p["id"], LLAMA)["latest_version"]
    ep = sdk.endpoints.create(p["id"], "chat", gpu_type="H200")
    ep = sdk.endpoints.deploy(p["id"], ep["id"], version["id"])
    assert ep["status"] == "ready" and ep["routes"][0]["model_name"] == LLAMA and ep["routes"][0]["traffic_percent"] == 100
    key = sdk.api_keys.create(p["id"], "app")
    assert key["secret"].endswith(key["last_four"])
    assert "secret" not in sdk.api_keys.list(p["id"])[0]          # shown once only

    app = client_for(token="", api_key=key["secret"])
    reply = app.chat.completions.create(ep["model"], [{"role": "user", "content": "Hello"}], max_tokens=16)
    assert reply["object"] == "chat.completion" and reply["model"] == ep["model"] and reply["usage"]["total_tokens"] > 0
    chunks = list(app.chat.completions.create(ep["model"], [{"role": "user", "content": "Hello"}], stream=True))
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
    assert text == app.chat.completions.create(ep["model"], [{"role": "user", "content": "Hello"}])["choices"][0]["message"]["content"]

    sdk.api_keys.revoke(p["id"], key["id"])
    with pytest.raises(AuthenticationError) as e:
        app.chat.completions.create(ep["model"], [{"role": "user", "content": "Hello"}])
    assert e.value.status == 401 and e.value.code
    sdk.endpoints.delete(p["id"], ep["id"])
    assert sdk.endpoints.list(p["id"]) == []


def test_pagination_follows_the_opaque_cursor(world, sdk):
    p = world["project"]
    for i in range(5):
        sdk.api_keys.create(p["id"], f"k{i}")
    seen = []
    first = sdk.request("GET", "/api-keys", params={"project_id": p["id"], "limit": 2})
    assert len(first["items"]) == 2 and first["next_cursor"]
    for k in sdk.paginate("/api-keys", {"project_id": p["id"]}, page_size=2):
        seen.append(k["name"])
    assert sorted(seen) == [f"k{i}" for i in range(5)]
    for i in range(3):
        sdk.endpoints.create(p["id"], f"ep{i}", gpu_type="H200")
    assert [e["name"] for e in sdk.endpoints.iter(p["id"], page_size=1)] == ["ep0", "ep1", "ep2"]


def test_error_envelope_becomes_typed_exceptions(world, sdk, http, client_for):
    p = world["project"]
    with pytest.raises(NotFound) as e:
        sdk.projects.get("no-such-project")
    assert (e.value.status, e.value.code, e.value.message) == (404, "not_found", "Project not found")
    sdk.endpoints.create(p["id"], "dup", gpu_type="H200")
    with pytest.raises(Conflict) as e:
        sdk.endpoints.create(p["id"], "dup", gpu_type="H200")
    assert e.value.code == "already_exists"
    with pytest.raises(ValidationError) as e:                       # FastAPI's {"detail": [...]} shape
        sdk.endpoints.create(p["id"], "Bad Name")
    assert e.value.code == "validation_error" and "name" in e.value.message
    with pytest.raises(ValidationError) as e:                       # the envelope with 422
        sdk.clusters.create(p["id"], "c9", "no-such-shape")
    assert e.value.code == "invalid_request"
    outsider = client_for(token="dev:app@harbourbank.test")         # no role in the project: it stays hidden
    with pytest.raises(NotFound):
        outsider.endpoints.list(p["id"])
    with pytest.raises(PermissionDenied) as e:                      # a service outside the organisation's plan
        sdk.projects.create("extra", services=["workspaces"])
    assert e.value.status == 403 and e.value.code == "service_not_in_plan"
    with pytest.raises(AuthenticationError):
        client_for(token="").projects.list()
    with pytest.raises(errors.AICloudError):
        sdk.chat.completions.create(LLAMA, [{"role": "user", "content": "hi"}])   # no API key configured


def test_bare_metal_order_list_release(world, sdk):
    p = world["project"]
    a = sdk.bare_metal.order(p["id"], "box", "H200", nodes=1)
    assert a["status"] == "allocated" and a["gpus"] == 8
    assert [x["id"] for x in sdk.bare_metal.list(p["id"])] == [a["id"]]
    assert sdk.bare_metal.get(p["id"], a["id"])["name"] == "box"
    with pytest.raises(errors.ApiError) as e:                       # 8 more GPUs fit, 16 more do not
        sdk.bare_metal.order(p["id"], "big", "H200", nodes=2)
    assert e.value.code == "quota_exceeded"
    assert sdk.bare_metal.release(p["id"], a["id"])["status"] in ("released", "releasing")


def test_clusters_create_scale_delete(world, sdk):
    from app.products.platform import adapters as pa
    clock = Clock()
    pa._clusters = pa.MockClusters(clock=clock, op_seconds=30)
    p = world["project"]
    shape = next(s for s in sdk.catalogue.get()["cluster_shapes"] if s["type"] == "kubernetes" and s["gpu_type"] == "H200")
    c = sdk.clusters.create(p["id"], "k1", shape["id"])
    assert c["status"] == "provisioning"
    with pytest.raises(Conflict):
        sdk.clusters.scale(p["id"], c["id"], 2)                    # still provisioning
    clock.t += 31
    assert sdk.clusters.get(p["id"], c["id"])["status"] == "ready"
    assert sdk.clusters.scale(p["id"], c["id"], 2)["nodes"] == 2
    assert sdk.clusters.delete(p["id"], c["id"])["status"] == "deleted"
    assert sdk.clusters.list(p["id"]) == [] and len(sdk.clusters.list(p["id"], include_deleted=True)) == 1


def test_instances_launch_and_release(world, sdk):
    p = world["project"]
    sku = next(s for s in sdk.catalogue.get(product="gpu_instance")["skus"] if s["pricing"] == "on_demand")
    i = sdk.instances.launch(p["id"], "box1", sku["id"])
    assert i["status"] == "running" and sdk.instances.list(p["id"])[0]["id"] == i["id"]
    assert sdk.instances.release(p["id"], i["id"])["status"] == "released"


def test_slurm_submit_and_list(world, sdk):
    p = world["project"]
    c = sdk.slurm.create_cluster(p["id"], "hpc", world["cluster_id"])
    assert c["status"] == "ready" and sdk.slurm.list_clusters(p["id"])[0]["id"] == c["id"]
    job = sdk.slurm.submit(p["id"], c["id"], "train", "#!/bin/bash\nsrun python train.py\n", gpus_per_node=2)
    assert job["gpus"] == 2 and "script" not in job                 # the script is not stored or echoed
    assert [j["id"] for j in sdk.slurm.list_jobs(p["id"], c["id"])] == [job["id"]]
    assert sdk.slurm.cancel_job(p["id"], c["id"], job["id"])["state"] in ("cancelled", "CANCELLED")


def test_batch_submit_status_results(world, sdk, http, client_for):
    from app.adapters import gateway as gw, metering as mt
    clock = Clock()
    gw.get_gateway().clock = clock
    mt._instance = mt.MockMetering(clock=clock)
    p = world["project"]
    sdk.serverless.signup(p["id"])
    key = sdk.api_keys.create(p["id"], "batch")
    app = client_for(token="", api_key=key["secret"])
    assert any(m["id"] == LLAMA for m in app.serverless.models())
    b = app.batches.submit([{"model": LLAMA, "messages": [{"role": "user", "content": f"Summarise {i}"}]} for i in range(3)])
    assert b["status"] == "in_progress" and b["request_counts"]["total"] == 3
    clock.t += 600
    done = app.batches.get(b["id"])
    assert done["status"] == "completed" and done["request_counts"]["completed"] == 3
    results = app.batches.results(b["id"])
    assert [r["custom_id"] for r in results] == ["request-0", "request-1", "request-2"]
    assert [x["id"] for x in app.batches.list()] == [b["id"]]


def test_tenant_isolation(world, sdk, http, client_for):
    """Another organisation's token sees none of Harbour Bank's resources (house rule 2)."""
    p = world["project"]
    ep = sdk.endpoints.create(p["id"], "chat", gpu_type="H200")
    a = sdk.bare_metal.order(p["id"], "box", "H200")
    other = client_for(token="dev:admin@other.test")
    assert all(x["id"] != p["id"] for x in other.projects.list())
    for call in (lambda: other.projects.get(p["id"]), lambda: other.endpoints.get(p["id"], ep["id"]),
                 lambda: other.bare_metal.get(p["id"], a["id"]), lambda: other.api_keys.list(p["id"])):
        with pytest.raises((NotFound, PermissionDenied)):
            call()
