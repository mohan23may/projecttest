"""Local development adapters (STORAGE/TRAINING/SERVING/GATEWAY_ADAPTER=local): the console end to end on one machine.

The trainer is replaced by a tiny script that writes what train_lora.py writes, so these tests need no torch. The last
test loads a real model; it runs only with LOCAL_MODEL_TEST=1 and torch, transformers and peft installed.
"""
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pytest

from app import config
from app.adapters import gateway as gw, serving as sv, storage as st, training as tr
from app.adapters.local_runtime import LocalGateway, LocalServing, resolve
from app.adapters.serving import EndpointSpec, Route
from app.workers import reconciler

from .conftest import ADMIN, DEV, OTHER

FAKE_TRAINER = '''
import argparse, json, pathlib
ap = argparse.ArgumentParser()
for a in ["--model", "--data", "--out", "--questions", "--epochs", "--lr", "--batch-size", "--lora-r", "--lora-alpha",
          "--max-length", "--device", "--max-steps"]:
    ap.add_argument(a)
a = ap.parse_args()
rows = [json.loads(l) for l in open(a.data, encoding="utf-8") if l.strip()]
print(f"device cpu, model {a.model}")
print(f"{len(rows)} examples from {a.data}")
for s in (1, 2):
    print(f"epoch 1 step {s}/2 loss {2.0 / s:.4f}", flush=True)
out = pathlib.Path(a.out) / "adapter"
out.mkdir(parents=True)
(out / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": a.model}))
(pathlib.Path(a.out) / "metrics.json").write_text(json.dumps({"steps": 2, "device": "cpu",
    "loss_by_epoch": [{"epoch": 1, "mean_loss": 1.5}]}))
'''


@pytest.fixture()
def local(client, tmp_path, monkeypatch):
    trainer = tmp_path / "fake_trainer.py"
    trainer.write_text(FAKE_TRAINER)
    monkeypatch.setattr(config, "LOCAL_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(config, "LOCAL_TRAINER", str(trainer))
    monkeypatch.setattr(config, "LOCAL_TRAIN_PYTHON", sys.executable)
    st._instance = st.LocalStorage()
    tr._instance = tr.LocalTraining()
    sv._instance = LocalServing()
    gw._instance = LocalGateway()
    return tmp_path / "data"


def q(project):
    return {"project_id": project["id"]}


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


PARA = " ".join(f"word{i}" for i in range(120))


def upload_documents(client, project, filename, raw, headers=DEV):
    r = client.post("/v1/datasets", params=q(project), json={"name": "notes", "format": "documents", "filename": filename},
                    headers=headers)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["uri"].endswith("/source" + Path(filename).suffix)
    path = d["upload"]["url"].split("localhost:8000", 1)[1]
    assert client.put(path, content=raw).status_code == 200            # the browser's PUT to the pre-signed URL
    return client.post(f"/v1/datasets/{d['id']}/complete", params=q(project), headers=headers)


def test_a_zipped_folder_becomes_a_text_dataset(client, project, local):
    raw = make_zip({"notes/a.txt": (PARA + "\n\n" + PARA).encode(), "notes/b.md": PARA.encode(), "notes/pic.png": b"\x89PNG",
                    "notes/empty.txt": b""})
    r = upload_documents(client, project, "notes.zip", raw)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ready" and d["rows"] == 2 and d["uri"].endswith(".jsonl")
    doc = d["validation"]["documents"]
    assert [f["file"] for f in doc["files"]] == ["notes/a.txt", "notes/b.md"]
    assert {s["file"] for s in doc["skipped"]} == {"notes/pic.png", "notes/empty.txt"} and doc["words"] == 360
    assert d["validation"]["shape"]["text"] == 2
    assert (local / "storage").is_dir()                                     # kept on disk, so it survives a restart
    assert st.LocalStorage().read_bytes(d["uri"]).count(b'"text"') == 2


def test_document_uploads_are_checked(client, project, local):
    r = client.post("/v1/datasets", params=q(project), json={"name": "bad", "format": "documents", "filename": "x.exe"}, headers=DEV)
    assert r.status_code == 422
    assert upload_documents(client, project, "broken.zip", b"not a zip").status_code == 422
    with pytest.raises(ValueError):
        st.get_storage().path_for("s3://../../etc/passwd")


def test_train_deploy_and_chat_on_one_machine(client, project, local, monkeypatch):
    """Upload documents, fine-tune with the local trainer, approve, deploy, and the gateway serves base + adapter."""
    d = upload_documents(client, project, "a.txt", (PARA + "\n\n" + PARA).encode()).json()
    items = client.get("/v1/models", params={**q(project), "source": "catalogue", "limit": 100}, headers=DEV).json()["items"]
    base = next(m for m in items if m["name"] == "qwen2.5-0.5b-instruct")["latest_version"]
    r = client.post("/v1/training-jobs", params=q(project), headers=DEV, json={
        "base_model_version_id": base["id"], "dataset_id": d["id"], "output_model_name": "notes-bot", "gpu_type": "H200",
        "gpu_count": 1, "hyperparams": {"epochs": 1, "max_steps": 2, "batch_size": 2, "max_seq_length": 256}})
    assert r.status_code == 201, r.text
    job = r.json()
    for _ in range(100):
        job = client.get(f"/v1/training-jobs/{job['id']}", params=q(project), headers=DEV).json()
        if job["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.1)
    assert job["status"] == "succeeded", job
    assert job["progress"]["final_loss"] == 1.5
    version = client.get(f"/v1/model-versions/{job['model_version_id']}", params=q(project), headers=DEV).json()
    assert version["artifact_uri"].startswith("file://") and version["kind"] == "lora"      # the adapter on this disk
    logs = client.get(f"/v1/training-jobs/{job['id']}/logs", params=q(project), headers=DEV).text
    assert "epoch 1 step 2/2 loss 1.0000" in logs and "event: end" in logs
    cmd = json.loads(next((local / "jobs").glob("local-*/job.json")).read_text())["command"]
    assert cmd[cmd.index("--model") + 1] == "Qwen/Qwen2.5-0.5B-Instruct" and cmd[cmd.index("--max-steps") + 1] == "2"

    vid = job["model_version_id"]
    assert client.post(f"/v1/model-versions/{vid}/approve", params=q(project), headers=ADMIN).status_code in (200, 409)
    from app import models
    from app.db import SessionLocal
    with SessionLocal() as db:                          # the evaluation gate is tested in phase 4; skip it here
        db.get(models.ModelVersion, vid).stage = "approved"
        db.commit()
    ep = client.post("/v1/endpoints", params=q(project), json={"name": "notes", "gpu_type": "H200"}, headers=DEV).json()
    r = client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(project), json={"model_version_id": vid}, headers=DEV)
    assert r.status_code == 200, r.text

    # State survives an API restart: new adapter instances read it back from LOCAL_DATA_DIR.
    serving, gateway = LocalServing(), LocalGateway()
    gateway.serving = serving
    routes = gateway._routes(ep["id"])
    assert len(routes) == 1 and routes[0].kind == "lora"
    base_model, adapter = resolve(routes[0])
    assert base_model == "Qwen/Qwen2.5-0.5B-Instruct" and Path(adapter, "adapter_config.json").exists()
    assert ep["model"] in gateway.published

    # The chat goes to the model; here stand-ins for transformers record what would be loaded (4 tokens in, 2 out).
    loaded = []

    class Ids:                                   # just enough of a tensor: .shape, .to() and [0, a:] slicing
        def __init__(self, shape):
            self.shape = shape
        def to(self, device):
            return self
        def __getitem__(self, idx):
            return Ids((self.shape[1] - idx[1].start,))

    class Tok:
        pad_token_id = eos_token_id = 0
        def apply_chat_template(self, messages, tokenize, add_generation_prompt):
            return "prompt"
        def __call__(self, text, return_tensors):
            return Batch(input_ids=Ids((1, 4)))
        def decode(self, ids, skip_special_tokens):
            return "an answer"

    class Batch(dict):
        def to(self, device):
            return self

    class Model:
        def generate(self, **kw):
            return Ids((1, 6))

    import contextlib
    import types
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(no_grad=contextlib.nullcontext))
    monkeypatch.setattr(gw.get_gateway().models, "get", lambda b, a: (loaded.append((b, a)), (Tok(), Model(), "cpu"))[1])
    gw.get_gateway().serving = sv.get_serving()
    r = client.post("/v1/playground/chat", params=q(project), headers=DEV,
                    json={"endpoint_id": ep["id"], "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["choices"][0]["message"]["content"] == "an answer" and body["served_by"]["adapter"] is True
    assert body["usage"] == {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}
    assert loaded == [("Qwen/Qwen2.5-0.5B-Instruct", adapter)]
    saved = json.loads((local / "gateway.json").read_text())
    assert saved["requests"][-1]["output_tokens"] == 2 and "hi" not in json.dumps(saved)       # counts only, no prompt

    # Another organisation cannot see or call any of it.
    assert client.get(f"/v1/training-jobs/{job['id']}", params=q(project), headers=OTHER).status_code in (403, 404)
    r = client.post("/v1/playground/chat", params=q(project), headers=OTHER,
                    json={"endpoint_id": ep["id"], "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code in (403, 404)


def test_route_resolution():
    lora = Route("v1", "file:///C:/Users/me/console/jobs/local-1/output/adapter", "lora", "hf://Qwen/Qwen2.5-0.5B-Instruct", 100)
    assert resolve(lora) == ("Qwen/Qwen2.5-0.5B-Instruct", "C:/Users/me/console/jobs/local-1/output/adapter")
    assert resolve(Route("v1", "file:///home/me/a%20b/adapter", "lora", "Qwen/X", 100)) == ("Qwen/X", "/home/me/a b/adapter")
    assert resolve(Route("v1", "hf://Qwen/Qwen2.5-0.5B-Instruct", "full", None, 100)) == ("Qwen/Qwen2.5-0.5B-Instruct", None)
    with pytest.raises(gw.GatewayError):
        resolve(Route("v1", "s3://bucket/adapter", "lora", "Qwen/X", 100))


def test_nothing_deployed_and_unknown_model(local):
    g = LocalGateway(serving=LocalServing())
    with pytest.raises(gw.GatewayError) as e:
        g.chat("nope", [{"role": "user", "content": "x"}], {})
    assert e.value.status == 404
    g.publish_endpoint("ep1", "http://x", "p/ep", "org", "proj")
    with pytest.raises(gw.GatewayError) as e:
        g.chat("p/ep", [{"role": "user", "content": "x"}], {})
    assert e.value.code == "nothing_deployed"
    assert "p/ep" in LocalGateway().published                                   # persisted


@pytest.mark.skipif(not os.getenv("LOCAL_MODEL_TEST"), reason="loads a real model; set LOCAL_MODEL_TEST=1")
def test_real_model_answers(local):
    pytest.importorskip("transformers")
    s = LocalServing()
    s.set_routes(s.create_endpoint(EndpointSpec("ep1", "org", "proj", "e", "dedicated", "H200", 1, 1, 1, "vllm", "direct")),
                 [Route("v1", "hf://Qwen/Qwen2.5-0.5B-Instruct", "full", None, 100)])
    g = LocalGateway(serving=s)
    g.publish_endpoint("ep1", "http://x", "p/e", "org", "proj")
    out = g.chat("p/e", [{"role": "user", "content": "What is the capital of France? Answer in one word."}], {"max_tokens": 10})
    assert "Paris" in out["choices"][0]["message"]["content"] and out["usage"]["completion_tokens"] > 0
