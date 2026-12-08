"""Phase 3: datasets and fine-tuning with the mock training adapter (SPEC.md 6, 7, 8 and 11).

Acceptance test 2 and the phase "done when" are here, plus tenant isolation for the new resources (test 1).
"""
import json

import pytest

from app.adapters import registry, storage as st, training as tr
from app.workers import reconciler

from .conftest import ADMIN, APP, DEV, OTHER

OPERATOR = {"X-Operator-Key": "dev-operator-key"}
GOOD = "\n".join(json.dumps(r) for r in [
    {"messages": [{"role": "user", "content": "What is 2+2?"}, {"role": "assistant", "content": "4"}]},
    {"messages": [{"role": "system", "content": "Be brief"}, {"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}]},
    {"prompt": "Capital of France?", "completion": "Paris"},
]).encode()


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture()
def clock(client):
    c = Clock()
    tr._instance = tr.MockTraining(queued_seconds=2, running_seconds=10, clock=c)
    return c


def q(project):
    return {"project_id": project["id"]}


def upload(client, project, name="support-chats", data=GOOD, headers=DEV):
    r = client.post("/v1/datasets", params=q(project), json={"name": name}, headers=headers)
    assert r.status_code == 201, r.text
    d = r.json()
    st.get_storage().put(d["uri"], data)
    return client.post(f"/v1/datasets/{d['id']}/complete", params=q(project), headers=headers)


def base_version(client, project, headers=DEV):
    items = client.get("/v1/models", params={**q(project), "source": "catalogue", "limit": 100}, headers=headers).json()["items"]
    return next(m for m in items if m["name"] == "llama-3.1-8b-instruct")["latest_version"]


def submit(client, project, dataset_id, headers=DEV, **extra):
    body = {"base_model_version_id": base_version(client, project, headers)["id"], "dataset_id": dataset_id,
            "output_model_name": "support-bot", "gpu_type": "H200", "gpu_count": 2, **extra}
    return client.post("/v1/training-jobs", params=q(project), json=body, headers=headers)


def job(client, project, job_id, headers=DEV):
    return client.get(f"/v1/training-jobs/{job_id}", params=q(project), headers=headers).json()


@pytest.fixture()
def dataset(client, project):
    r = upload(client, project)
    assert r.status_code == 200 and r.json()["status"] == "ready", r.text
    return r.json()


# Datasets

def test_upload_returns_a_presigned_url_and_validates(client, project):
    r = client.post("/v1/datasets", params=q(project), json={"name": "chats"}, headers=DEV).json()
    assert r["status"] == "awaiting_upload" and r["upload"]["method"] == "PUT" and "signature=" in r["upload"]["url"]
    assert r["uri"].startswith(f"s3://console-datasets/") and project["id"] in r["uri"]
    early = client.post(f"/v1/datasets/{r['id']}/complete", params=q(project), headers=DEV)
    assert early.status_code == 409 and early.json()["error"]["code"] == "upload_missing"
    st.get_storage().put(r["uri"], GOOD)
    done = client.post(f"/v1/datasets/{r['id']}/complete", params=q(project), headers=DEV).json()
    assert done["status"] == "ready" and done["rows"] == 3 and done["size_bytes"] == len(GOOD)
    assert done["validation"]["shape"] == {"chat": 2, "completion": 1, "text": 0}


def test_invalid_rows_are_reported_by_line_without_content(client, project):
    bad = GOOD + b"\nnot json\n" + json.dumps({"messages": [{"role": "user", "content": "secret-words-991"}]}).encode()
    d = upload(client, project, name="broken", data=bad).json()
    assert d["status"] == "invalid" and d["rows"] == 3
    assert d["validation"]["errors"] == [{"line": 4, "reason": "invalid JSON"},
                                         {"line": 5, "reason": "no assistant message to learn from"}]
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:                       # the console keeps counts, never the data
        for table in models.Base.metadata.sorted_tables:
            for row in db.execute(table.select()).all():
                assert "secret-words-991" not in str(row)


def test_empty_file_is_invalid(client, project):
    assert upload(client, project, name="empty", data=b"").json()["status"] == "invalid"


def test_pointing_outside_the_project_is_refused(client, project):
    other = client.post("/v1/projects", json={"name": "research", "services": ["models"]}, headers=ADMIN).json()
    foreign = f"s3://console-datasets/{other['id']}/x.jsonl"
    for uri in (foreign, "s3://someone-elses-bucket/data.jsonl",
                f"s3://console-datasets/{project['id']}/../{other['id']}/x.jsonl"):
        r = client.post("/v1/datasets", params=q(project), json={"name": "pointed", "uri": uri}, headers=DEV)
        assert r.status_code == 422 and r.json()["error"]["code"] == "uri_outside_project", uri


def test_pointing_to_data_in_the_project(client, project):
    org = client.get("/v1/organisation", headers=ADMIN).json()["id"]
    uri = f"s3://console-datasets/{org}/{project['id']}/imports/batch1.jsonl"
    st.get_storage().put(uri, GOOD)
    r = client.post("/v1/datasets", params=q(project), json={"name": "imported", "uri": uri}, headers=DEV)
    assert r.status_code == 201 and r.json()["status"] == "ready" and r.json()["upload"] is None


def test_mock_presigned_url_accepts_the_upload(client, project):
    r = client.post("/v1/datasets", params=q(project), json={"name": "via-url"}, headers=DEV).json()
    path = r["upload"]["url"].split("localhost:8000", 1)[1]
    assert client.put(path, content=GOOD).status_code == 200            # no sign-in: the signature is the credential
    assert client.post(f"/v1/datasets/{r['id']}/complete", params=q(project), headers=DEV).json()["status"] == "ready"
    tampered = path.replace("signature=", "signature=0")
    assert client.put(tampered, content=b"x").status_code == 403
    other_uri = path.replace(project["id"], "someone-else")
    assert client.put(other_uri, content=b"x").status_code == 403


# Fine-tuning

def test_job_finishes_and_a_candidate_version_appears_with_lineage(client, project, dataset, clock):   # "done when", test 2
    r = submit(client, project, dataset["id"])
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["status"] == "queued" and j["base_model"] == "meta-llama/Llama-3.1-8B-Instruct"

    clock.t += 3
    assert job(client, project, j["id"])["status"] == "running"
    clock.t += 10
    reconciler.run_once()
    reconciler.run_once()                                 # a second pass must not register again
    done = job(client, project, j["id"])
    assert done["status"] == "succeeded" and done["gpu_seconds"] == 20 and done["model_version_id"]

    versions = client.get(f"/v1/models/{j['model_id']}/versions", params=q(project), headers=DEV).json()["items"]
    assert len(versions) == 1
    v = client.get(f"/v1/model-versions/{versions[0]['id']}", params=q(project), headers=DEV).json()
    assert v["stage"] == "candidate" and v["kind"] == "lora" and v["artifact_uri"] == j["output_uri"]
    assert v["lineage"]["job_id"] == j["id"] and v["lineage"]["dataset_id"] == dataset["id"]
    assert v["lineage"]["base_model"] == "meta-llama/Llama-3.1-8B-Instruct" and v["model"]["source"] == "fine_tuned"
    assert sum(1 for c in registry.get_registry().calls if c[0] == "register_version" and c[1].endswith(".support-bot")) == 1


def test_a_second_job_adds_version_two_to_the_same_model(client, project, dataset, clock):
    first = submit(client, project, dataset["id"]).json()
    clock.t += 20
    reconciler.run_once()
    second = submit(client, project, dataset["id"], hyperparams={"epochs": 5}).json()
    assert second["model_id"] == first["model_id"]
    clock.t += 20
    reconciler.run_once()
    versions = client.get(f"/v1/models/{first['model_id']}/versions", params=q(project), headers=DEV).json()["items"]
    assert [v["version"] for v in versions] == [2, 1]


def test_failed_job_registers_nothing(client, project, dataset, clock):
    tr.get_training().fail_next = True
    j = submit(client, project, dataset["id"]).json()
    clock.t += 20
    done = job(client, project, j["id"])
    assert done["status"] == "failed" and "diverged" in done["message"] and done["model_version_id"] is None
    assert client.get(f"/v1/models/{j['model_id']}/versions", params=q(project), headers=DEV).json()["items"] == []


def test_cancel(client, project, dataset, clock):
    j = submit(client, project, dataset["id"]).json()
    clock.t += 5
    r = client.post(f"/v1/training-jobs/{j['id']}/cancel", params=q(project), headers=DEV)
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["gpu_seconds"] == 6
    clock.t += 30
    assert job(client, project, j["id"])["status"] == "cancelled"
    again = client.post(f"/v1/training-jobs/{j['id']}/cancel", params=q(project), headers=DEV)
    assert again.status_code == 409 and again.json()["error"]["code"] == "not_cancellable"


def test_registry_failure_is_retried(client, project, dataset, clock):
    j = submit(client, project, dataset["id"]).json()
    reg = registry.get_registry()
    real = reg.register_version
    reg.register_version = lambda *a: (_ for _ in ()).throw(registry.RegistryError("MLflow is down"))
    clock.t += 20
    pending = job(client, project, j["id"])
    assert pending["status"] == "succeeded" and pending["model_version_id"] is None and "retried" in pending["message"]
    reg.register_version = real
    reconciler.run_once()
    assert job(client, project, j["id"])["model_version_id"] is not None


def test_logs_stream_as_server_sent_events(client, project, dataset, clock):
    j = submit(client, project, dataset["id"]).json()
    clock.t += 20
    with client.stream("GET", f"/v1/training-jobs/{j['id']}/logs", params=q(project), headers=DEV) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        text = "".join(r.iter_text())
    assert "data: step 10/10" in text and text.rstrip().endswith("event: end\ndata: succeeded")


def test_log_lines_only_grow(client, project, dataset, clock):
    j = submit(client, project, dataset["id"]).json()
    ext = next(iter(tr.get_training().jobs))
    seen = []
    for step in (0, 3, 5, 8, 20):
        clock.t += step
        lines = list(tr.get_training().logs(ext))
        assert lines[:len(seen)] == seen
        seen = lines
    assert sum(1 for line in seen if line.startswith("step ")) == 10


def test_jobs_need_a_ready_dataset_quota_and_a_cluster(client, project, clock):
    pending = client.post("/v1/datasets", params=q(project), json={"name": "later"}, headers=DEV).json()
    r = submit(client, project, pending["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "dataset_not_ready"
    ds = upload(client, project).json()
    r = submit(client, project, ds["id"], gpu_count=9)                  # project quota is 8
    assert r.status_code == 403 and r.json()["error"]["code"] == "quota_exceeded"
    assert submit(client, project, ds["id"], gpu_count=8).status_code == 201
    r = submit(client, project, ds["id"], gpu_count=1)                  # the running job holds all 8
    assert r.json()["error"]["code"] == "quota_exceeded"
    endpoint = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200"}, headers=DEV)
    assert endpoint.json()["error"]["code"] == "quota_exceeded"         # jobs and endpoints share the quota
    clock.t += 20
    reconciler.run_once()
    assert submit(client, project, ds["id"], gpu_count=1).status_code == 201

    bare = client.post("/v1/projects", json={"name": "no-cluster", "services": ["models"]}, headers=ADMIN).json()
    d = client.post("/v1/datasets", params=q(bare), json={"name": "d1"}, headers=ADMIN).json()
    st.get_storage().put(d["uri"], GOOD)
    client.post(f"/v1/datasets/{d['id']}/complete", params=q(bare), headers=ADMIN)
    r = submit(client, bare, d["id"], headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_cluster"


def test_bad_inputs(client, project, dataset, clock):
    r = submit(client, project, dataset["id"], hyperparams={"epochs": 3, "evil": 1})
    assert r.status_code == 422
    r = submit(client, project, dataset["id"], method="full")
    assert r.status_code == 422
    client.post("/v1/models", params=q(project), json={"name": "support-bot"}, headers=DEV)   # an uploaded model takes the name
    r = submit(client, project, dataset["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_exists"


def test_fine_tuned_version_deploys_once_approved(client, project, dataset, clock):
    j = submit(client, project, dataset["id"]).json()
    clock.t += 20
    vid = job(client, project, j["id"])["model_version_id"]
    endpoint = client.post("/v1/endpoints", params=q(project), json={"name": "chat", "gpu_type": "H200", "max_replicas": 1},
                           headers=DEV).json()
    deploy = lambda: client.post(f"/v1/endpoints/{endpoint['id']}/deploy", params=q(project), json={"model_version_id": vid}, headers=DEV)
    assert deploy().json()["error"]["code"] == "version_not_approved"
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:                         # evaluation and approval are phase 4
        db.get(models.ModelVersion, vid).stage = "approved"
        db.commit()
    from app.adapters import serving
    assert deploy().status_code == 200
    loads = [c for c in serving.get_serving().calls if c[0] == "load_adapter"]
    assert loads[-1][2] == "meta-llama/Llama-3.1-8B-Instruct" and loads[-1][3] == j["output_uri"]


def test_roles_and_service(client, project, dataset, clock):
    assert client.get("/v1/datasets", params=q(project), headers=APP).status_code in (403, 404)
    body = {"base_model_version_id": base_version(client, project)["id"], "dataset_id": dataset["id"],
            "output_model_name": "app-bot", "gpu_type": "H200"}
    assert client.post("/v1/training-jobs", params=q(project), json=body, headers=APP).status_code in (403, 404)
    client.put(f"/v1/projects/{project['id']}/services", json={"services": ["k8s", "inference"]}, headers=ADMIN)
    r = client.get("/v1/training-jobs", params=q(project), headers=DEV)
    assert r.status_code == 403 and r.json()["error"]["code"] == "service_not_enabled"


def test_changes_are_audited(client, project, dataset, clock):
    j = submit(client, project, dataset["id"]).json()
    clock.t += 20
    reconciler.run_once()
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:
        rows = db.query(models.AuditLog).order_by(models.AuditLog.at).all()
    actions = [(a.actor, a.action) for a in rows if a.action.startswith(("dataset", "training", "model"))]
    assert actions == [("dev@harbourbank.test", "dataset.create"), ("dev@harbourbank.test", "dataset.validate"),
                       ("dev@harbourbank.test", "training_job.create"), ("reconciler", "training_job.status"),
                       ("reconciler", "model_version.register")]


def test_tenant_isolation(client, project, dataset, clock):                            # test 1 for the new resources
    j = submit(client, project, dataset["id"]).json()
    for path in ("/v1/datasets", "/v1/training-jobs", f"/v1/datasets/{dataset['id']}", f"/v1/training-jobs/{j['id']}"):
        assert client.get(path, params=q(project), headers=OTHER).status_code == 404, path

    org = client.post("/v1/internal/organisations", json={"name": "Rival", "gpu_quota_total": 8, "admin_email": "admin@rival.test"},
                      headers=OPERATOR).json()
    client.put(f"/v1/internal/organisations/{org['id']}/entitlements", json={"services": ["models", "k8s"]}, headers=OPERATOR)
    rival = {"Authorization": "Bearer dev:admin@rival.test"}
    rp = client.post("/v1/projects", json={"name": "rival-lab", "gpu_quota": 4, "services": ["models"],
                                           "new_cluster": {"name": "r1", "type": "kubernetes", "gpu_type": "H100", "gpu_count": 4}},
                     headers=rival).json()
    rq = {"project_id": rp["id"]}
    assert client.get("/v1/datasets", params=rq, headers=rival).json()["items"] == []
    assert client.get("/v1/training-jobs", params=rq, headers=rival).json()["items"] == []
    assert client.get(f"/v1/datasets/{dataset['id']}", params=rq, headers=rival).status_code == 404
    assert client.post(f"/v1/datasets/{dataset['id']}/complete", params=rq, headers=rival).status_code == 404
    assert client.get(f"/v1/training-jobs/{j['id']}", params=rq, headers=rival).status_code == 404
    assert client.post(f"/v1/training-jobs/{j['id']}/cancel", params=rq, headers=rival).status_code == 404
    assert client.get(f"/v1/training-jobs/{j['id']}/logs", params=rq, headers=rival).status_code == 404
    # Training on the victim's dataset from the rival's project is refused.
    r = submit(client, rp, dataset["id"], headers=rival)
    assert r.status_code == 404
    # Pointing a dataset at the victim's files is refused.
    r = client.post("/v1/datasets", params=rq, json={"name": "steal", "uri": dataset["uri"]}, headers=rival)
    assert r.status_code == 422
