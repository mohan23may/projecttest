"""Fine-tuning through the HTTP API with the mock adapters (docs/FINE-TUNING.md): methods and support, estimates priced
by the billing adapter, each objective launched, metrics and checkpoints recorded as numbers, cancel and resume from
a checkpoint, LLM-as-judge results and the judge gate, checkpoint registration and LoRA hot-load with max_loras,
weights import, and tenant isolation for every new resource."""
import json

import pytest

from app.adapters import evaluation as ev_adapter, serving as sv, storage as st, training as tr, weights as wa
from app.db import SessionLocal
from app.finetuning import weights as wts
from app.products.workloads.tables import TrainingCheckpoint, TrainingMetric

from .conftest import DEV
from .workloads_support import RIVAL, VIEWER, Clock, lab, q, rival  # noqa: F401

ROWS = {
    "jsonl": [{"messages": [{"role": "user", "content": f"Question {i}?"}, {"role": "assistant", "content": f"Answer {i}."}]} for i in range(40)],
    "preference": [{"prompt": f"Explain fee {i}", "chosen": f"Fee {i} is waived over $5k.", "rejected": "No idea."} for i in range(40)],
    "prompts": [{"prompt": f"What is {i} + {i}?", "reference": 2 * i} for i in range(40)],
    "text": [{"text": f"Clause {i}: interest accrues daily on the closing balance."} for i in range(40)],
}


@pytest.fixture()
def clock(client):
    c = Clock()
    tr._instance = tr.MockTraining(queued_seconds=1, running_seconds=10, clock=c)
    ev_adapter._instance = ev_adapter.MockEval(queued_seconds=1, running_seconds=3, clock=c)
    return c


def dataset(client, project, fmt="jsonl", name=None, rows=None, headers=DEV):
    d = client.post("/v1/datasets", params=q(project), json={"name": name or f"ds-{fmt}", "format": fmt}, headers=headers).json()
    st.get_storage().put(d["uri"], "\n".join(json.dumps(r) for r in (rows or ROWS[fmt])).encode())
    r = client.post(f"/v1/datasets/{d['id']}/complete", params=q(project), headers=headers)
    assert r.json()["status"] == "ready", r.text
    return r.json()


def version_of(client, project, name="llama-3.1-8b-instruct"):
    items = client.get("/v1/models", params=q(project, source="catalogue", limit=100), headers=DEV).json()["items"]
    return next(m for m in items if m["name"] == name)["latest_version"]["id"]


def body(client, project, objective="sft", method="lora", ds=None, base="llama-3.1-8b-instruct", name="bot", **extra):
    fmt = {"sft": "jsonl", "dpo": "preference", "rft": "prompts", "distillation": "prompts", "pretrain": "text"}[objective]
    ds = ds or dataset(client, project, fmt, name=f"ds-{name}")["id"]
    return {"base_model_version_id": version_of(client, project, base), "dataset_id": ds, "output_model_name": name,
            "objective": objective, "method": method, "gpu_type": "H200", **extra}


def launch(client, project, **kw):
    r = client.post("/v1/workloads/fine-tunes", params=q(project), json=body(client, project, **kw), headers=DEV)
    assert r.status_code == 201, r.text
    return r.json()


def get(client, project, ft_id, path=""):
    r = client.get(f"/v1/workloads/fine-tunes/{ft_id}{path}", params=q(project), headers=DEV)
    assert r.status_code == 200, r.text
    return r.json()


REWARD = {"graders": [{"type": "numeric", "tolerance": 0}, {"type": "regex", "pattern": r"\d+", "weight": 0.5},
                      {"type": "llm_judge", "model": "llama-3.3-70b-instruct", "rubric": "Score 1 if the arithmetic is right."}]}


def test_methods_and_hyperparameters(client, lab):
    m = client.get("/v1/workloads/fine-tuning/methods", params=q(lab), headers=DEV).json()
    assert [o["key"] for o in m["objectives"]] == ["sft", "dpo", "rft", "distillation", "pretrain", "vision_sft"]
    assert [x["key"] for x in m["methods"]] == ["lora", "qlora", "full"]
    vl = next(b for b in m["base_models"] if b["name"] == "qwen2.5-vl-7b-instruct")
    assert vl["support"]["vision_sft"]["lora"]["supported"] and not vl["support"]["dpo"]["lora"]["supported"]
    assert "llama-3.3-70b-instruct" in m["judge_models"] and m["dataset_kinds"] == ["chat", "preference", "prompts", "text", "multimodal"]
    h = client.get("/v1/workloads/fine-tuning/hyperparameters", headers=DEV,
                   params=q(lab, base_model_version_id=version_of(client, lab), objective="dpo", method="lora")).json()
    assert h["supported"] and h["presets"]["recommended"]["beta"] == 0.1 and h["presets"]["quick"]["max_steps"] == 50
    assert {f["key"] for f in h["fields"]} >= {"beta", "pref_loss", "lora_rank"}
    bad = client.get("/v1/workloads/fine-tuning/hyperparameters", headers=DEV,
                     params=q(lab, base_model_version_id=version_of(client, lab, "gpt-oss-20b"), objective="sft", method="full")).json()
    assert bad["supported"] is False and "mixture-of-experts" in bad["reason"]


def test_estimate_is_priced_by_the_billing_rate_card(client, lab):
    b = body(client, lab, "sft", "lora")
    e = client.post("/v1/workloads/fine-tunes/estimate", params=q(lab), json={k: v for k, v in b.items() if k != "output_model_name"},
                    headers=DEV).json()
    assert e["sizing"]["gpu_count"] == 1 and e["train_rows"] == 40 and e["total_steps"] == 3 * 3
    line = e["estimate"]["lines"][0]
    assert line["sku"] == "gpu.H200.training" and line["unit_price"] == 3.5 and line["pricing_unit"] == "GPU-hour"
    assert line["amount"] == pytest.approx(line["quantity"] * 3.5, abs=0.02) and e["estimate"]["total"] == line["amount"]
    assert e["estimate"]["per_million_training_tokens"] > 0 and e["estimate"]["source"] == "billing rate card"
    full = client.post("/v1/workloads/fine-tunes/estimate", params=q(lab), headers=DEV,
                       json={**b, "method": "full", "gpu_count": 1}).json()
    assert full["error"]["code"] == "insufficient_gpus"
    distil = client.post("/v1/workloads/fine-tunes/estimate", params=q(lab), headers=DEV,
                         json=body(client, lab, "distillation", base="qwen2.5-1.5b-instruct", name="d1", teacher_model="llama-3.3-70b-instruct")).json()
    assert [x["sku"] for x in distil["estimate"]["lines"]] == ["gpu.H200.training", "serverless.input_tokens", "serverless.output_tokens"]


@pytest.mark.parametrize("objective,method,base,extra", [
    ("sft", "qlora", "llama-3.1-8b-instruct", {}),
    ("sft", "full", "llama-3.1-8b-instruct", {}),
    ("dpo", "lora", "qwen2.5-7b-instruct", {"hyperparams": {"beta": 0.2}}),
    ("rft", "lora", "qwen2.5-1.5b-instruct", {"reward": REWARD}),
    ("distillation", "lora", "qwen2.5-1.5b-instruct", {"teacher_model": "llama-3.3-70b-instruct"}),
    ("pretrain", "full", "qwen2.5-0.5b-instruct", {}),
])
def test_each_objective_launches_and_trains(client, lab, clock, objective, method, base, extra):
    ft = launch(client, lab, objective=objective, method=method, base=base, name=f"{objective}-{method}", **extra)
    assert ft["objective"] == objective and ft["method"] == method and ft["status"] == "training"
    assert ft["spec"]["sizing"]["gpu_count"] >= 1 and ft["spec"]["estimate"]["total"] > 0
    clock.t += 30
    ft = get(client, lab, ft["id"])
    assert ft["training_job"]["status"] == "succeeded"
    assert ft["model_version"]["kind"] == ("lora" if method == "lora" else "full")
    m = get(client, lab, ft["id"], "/metrics")
    assert m["series"]["loss"] and all(isinstance(v, (int, float)) for _, v in m["series"]["loss"])
    if objective == "dpo":
        assert "reward_margin" in m["keys"] and ft["spec"]["hyperparams"]["beta"] == 0.2
    if objective == "rft":
        assert "reward_mean" in m["keys"]
        rubric = ft["spec"]["reward"]["graders"][2]
        assert "rubric" not in rubric and rubric["rubric_uri"].endswith("rubric-2.txt")
        assert st.get_storage().read_bytes(rubric["rubric_uri"]) == b"Score 1 if the arithmetic is right."
    assert ft["progress"]["step"] == ft["progress"]["total_steps"] and ft["cost"]["amount"] > 0
    manifest = get(client, lab, ft["id"], "/manifest")
    assert manifest["manifests"][-1]["kind"] == "TrainJob" and manifest["framework"] == ("trl-grpo" if objective == "rft" else "llamafactory")
    assert "arithmetic" not in json.dumps(manifest)


def test_request_checks(client, lab):
    def post(**kw):
        r = client.post("/v1/workloads/fine-tunes", params=q(lab), json=kw, headers=DEV)
        return r.status_code, r.json().get("error", {}).get("code"), r.json()
    chat = dataset(client, lab, "jsonl")["id"]
    pref = dataset(client, lab, "preference")["id"]
    base = version_of(client, lab)
    common = {"base_model_version_id": base, "output_model_name": "x1", "gpu_type": "H200"}
    assert post(**common, dataset_id=chat, objective="dpo")[1] == "wrong_dataset_kind"
    assert post(**common, dataset_id=pref, objective="dpo", hyperparams={"beta": 5})[1] == "invalid_hyperparameters"
    s, code, out = post(**common, dataset_id=chat, hyperparams={"lora_rank": 0, "nope": 1})
    assert code == "invalid_hyperparameters" and {e["field"] for e in out["error"]["errors"]} == {"lora_rank", "nope"}
    assert post(**common, dataset_id=chat, objective="vision_sft")[1] == "method_not_supported"
    assert post(**{**common, "base_model_version_id": version_of(client, lab, "gpt-oss-20b")}, dataset_id=chat, method="full")[1] == "method_not_supported"
    prompts = dataset(client, lab, "prompts")["id"]
    assert post(**common, dataset_id=prompts, objective="rft")[1] == "invalid_reward"
    assert post(**common, dataset_id=prompts, objective="rft", reward={"graders": [{"type": "regex", "pattern": "("}]})[1] == "invalid_reward"
    no_ref = dataset(client, lab, "prompts", name="noref", rows=[{"prompt": "hi"}])["id"]
    assert post(**common, dataset_id=no_ref, objective="rft", reward={"graders": [{"type": "exact_match"}]})[1] == "reference_missing"
    assert post(**common, dataset_id=chat, reward=REWARD)[1] == "invalid_request"
    assert post(**common, dataset_id=prompts, objective="distillation", teacher_model="qwen2.5-7b-instruct")[1] == "invalid_teacher"
    assert post(**common, dataset_id=chat, min_win_rate=0.6)[1] == "invalid_request"          # no validation prompts
    assert post(**common, dataset_id=chat, judge_model="nope", validation_split=0.1)[1] == "invalid_judge"
    assert post(**common, dataset_id=chat, validation_dataset_id=chat, validation_split=0.1)[1] == "invalid_request"
    assert post(**common, dataset_id=chat, gpu_count=12)[1] == "sizing_failed"
    assert client.post("/v1/workloads/fine-tunes", params=q(lab), headers=DEV,
                       json={**common, "dataset_id": chat, "method": "dora"}).status_code == 422


def test_metrics_and_checkpoints_are_recorded_as_numbers(client, lab, clock):
    rows = ROWS["jsonl"] * 20                                              # 800 rows: 150 steps at batch 16
    ds = dataset(client, lab, "jsonl", name="big", rows=rows)["id"]
    ft = launch(client, lab, ds=ds, validation_split=0.1, hyperparams={"checkpoint_every_steps": 50})
    total = ft["spec"]["total_steps"]
    assert total == 135 and ft["spec"]["judge_model"] == "llama-3.3-70b-instruct"
    clock.t += 6                                                           # half way
    mid = get(client, lab, ft["id"])
    assert 0 < mid["progress"]["step"] < total
    cps = get(client, lab, ft["id"], "/checkpoints")["items"]
    assert [c["step"] for c in cps] == [50]
    clock.t += 30
    get(client, lab, ft["id"])
    cps = get(client, lab, ft["id"], "/checkpoints")["items"]
    assert [c["step"] for c in cps] == [50, 100, 135] and all(c["eval_loss"] and c["size_bytes"] > 0 for c in cps)
    with SessionLocal() as db:
        rows = db.query(TrainingMetric).filter_by(fine_tune_id=ft["id"]).all()
        assert len({r.step for r in rows}) == len(rows) and rows
        for r in rows:
            assert all(isinstance(v, (int, float)) for v in r.values.values())
        assert db.query(TrainingCheckpoint).filter_by(fine_tune_id=ft["id"]).count() == 3
    m = get(client, lab, ft["id"], "/metrics")
    assert {"loss", "eval_loss", "learning_rate", "grad_norm", "tokens_per_second"} <= set(m["keys"])
    steps = [s for s, _ in m["series"]["loss"]]
    assert steps == sorted(steps) and steps[-1] == total
    clock.t += 10
    done = get(client, lab, ft["id"])
    assert done["evaluation"]["held_out_loss"] == cps[-1]["eval_loss"]
    judge = done["evaluation"]["judge"]
    assert judge["status"] == "succeeded" and set(judge["results"]) == {"n", "wins", "losses", "ties", "win_rate", "judge_model", "position_swapped"}
    r = judge["results"]
    assert r["wins"] + r["losses"] + r["ties"] == r["n"] and 0 <= r["win_rate"] <= 1
    logs = get(client, lab, ft["id"], "/logs")["lines"]
    assert any("checkpoint saved at step 50" in line for line in logs)


def test_judge_gate_blocks_promotion_below_min_win_rate(client, lab, clock):
    ev_adapter.get_eval().lead = -0.05                                    # lm-eval gate passes with max_regression, judge loses
    ft = launch(client, lab, validation_split=0.1, min_win_rate=0.6, max_regression=0.1)
    clock.t += 15
    get(client, lab, ft["id"])
    clock.t += 10
    ft = get(client, lab, ft["id"])
    assert ft["model_version"]["evaluation"]["gate_passed"] is True
    assert ft["evaluation"]["judge"]["results"]["win_rate"] < 0.6 and ft["status"] == "rejected"
    r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/promote", params=q(lab), headers=DEV,
                    json={"new_endpoint": {"name": "judged", "gpu_type": "H200"}})
    assert r.status_code == 409
    ev_adapter.get_eval().lead = 0.05
    again = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/judge", params=q(lab), headers=DEV, json={"judge_model": "llama-3.3-70b-instruct"})
    assert again.status_code == 201
    clock.t += 10
    assert get(client, lab, ft["id"])["status"] == "ready_to_promote"


def test_cancel_and_resume_from_checkpoint(client, lab, clock):
    ds = dataset(client, lab, "jsonl", name="big", rows=ROWS["jsonl"] * 20)["id"]
    ft = launch(client, lab, ds=ds, hyperparams={"checkpoint_every_steps": 50})
    clock.t += 1 + 8                                                      # about step 108 of 135
    out = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/cancel", params=q(lab), headers=DEV)
    assert out.status_code == 200 and out.json()["training_job"]["status"] == "cancelled"
    assert out.json()["status"] == "training_cancelled"
    assert client.post(f"/v1/workloads/fine-tunes/{ft['id']}/cancel", params=q(lab), headers=DEV).status_code == 409
    cps = get(client, lab, ft["id"], "/checkpoints")["items"]
    assert [c["step"] for c in cps] == [50, 100]
    r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/resume", params=q(lab), headers=DEV, json={"checkpoint_id": cps[-1]["id"]})
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["spec"]["resumed_from_checkpoint_id"] == cps[-1]["id"] and new["output_model_name"] == ft["output_model_name"]
    ext = next(k for k, j in tr.get_training().jobs.items() if j["spec"].resume_from)
    assert tr.get_training().jobs[ext]["spec"].resume_from == cps[-1]["uri"] and tr.get_training().jobs[ext]["spec"].resume_step == 100
    clock.t += 30
    resumed = get(client, lab, new["id"])
    assert resumed["training_job"]["status"] == "succeeded" and resumed["model_version"]["version"] == 1
    first_step = get(client, lab, new["id"], "/metrics")["series"]["loss"][0][0]
    assert first_step > 100                                               # continued, not restarted
    assert "resuming from" in " ".join(get(client, lab, new["id"], "/logs")["lines"])
    running = launch(client, lab, name="other")
    assert client.post(f"/v1/workloads/fine-tunes/{running['id']}/resume", params=q(lab), headers=DEV,
                       json={"checkpoint_id": cps[0]["id"]}).status_code == 409


def test_register_and_hot_load_a_lora_checkpoint(client, lab, clock):
    from app.adapters import serving
    serving.get_serving().max_loras = 1
    ep = client.post("/v1/endpoints", params=q(lab), json={"name": "base", "gpu_type": "H200"}, headers=DEV).json()
    assert client.post(f"/v1/endpoints/{ep['id']}/deploy", params=q(lab), headers=DEV,
                       json={"model_version_id": version_of(client, lab)}).status_code == 200
    ds = dataset(client, lab, "jsonl", name="big", rows=ROWS["jsonl"] * 20)["id"]
    ft = launch(client, lab, ds=ds, hyperparams={"checkpoint_every_steps": 50})
    clock.t += 30
    get(client, lab, ft["id"])
    cps = get(client, lab, ft["id"], "/checkpoints")["items"]
    early = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cps[0]['id']}/deploy", params=q(lab), headers=DEV,
                        json={"endpoint_id": ep["id"]})
    assert early.status_code == 409 and early.json()["error"]["code"] == "not_promotable"      # its evaluation is running
    reg = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cps[0]['id']}/register", params=q(lab), headers=DEV)
    assert reg.status_code == 201 and reg.json()["model_version"]["kind"] == "lora" and reg.json()["checkpoint"]["model_version_id"]
    clock.t += 10
    r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cps[0]['id']}/deploy", params=q(lab), headers=DEV,
                    json={"endpoint_id": ep["id"], "adapter_name": "step-50"})
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "lora_hot_load" and r.json()["adapter"]["name"] == "step-50"
    assert ("load_adapter", next(iter(serving.get_serving().endpoints)), "step-50", cps[0]["uri"]) in serving.get_serving().calls
    full = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cps[1]['id']}/register", params=q(lab), headers=DEV)
    clock.t += 10
    again = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cps[1]['id']}/deploy", params=q(lab), headers=DEV,
                        json={"endpoint_id": ep["id"], "adapter_name": "step-100"})
    assert full.status_code == 201 and again.status_code == 409 and again.json()["error"]["code"] == "max_loras_reached"


def test_full_checkpoint_deploys_to_its_own_deployment(client, lab, clock):
    ft = launch(client, lab, method="full", name="full-bot")
    clock.t += 30
    get(client, lab, ft["id"])
    cp = get(client, lab, ft["id"], "/checkpoints")["items"][-1]
    client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cp['id']}/register", params=q(lab), headers=DEV)
    clock.t += 10
    need = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cp['id']}/deploy", params=q(lab), headers=DEV, json={})
    assert need.status_code == 422
    r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}/checkpoints/{cp['id']}/deploy", params=q(lab), headers=DEV,
                    json={"new_endpoint": {"name": "full-ckpt", "gpu_type": "H200", "gpus_per_replica": 1}})
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "dedicated" and r.json()["endpoint"]["status"] == "ready"


# ---- weights import ----

def _upload(client, project, name, files: dict[str, bytes]):
    r = client.post("/v1/workloads/weights-imports/uploads", params=q(project), headers=DEV, json={"name": name, "files": list(files)})
    assert r.status_code == 201, r.text
    for u in r.json()["uploads"]:
        st.get_storage().put(u["uri"], files[u["path"]])
    return r.json()["uri"]


def _model(arch="Qwen2ForCausalLM"):
    return {"model.safetensors": wts.build_safetensors({"w": ("BF16", [32, 8])}),
            "config.json": json.dumps({"architectures": [arch], "hidden_size": 8, "num_hidden_layers": 2, "vocab_size": 32}).encode()}


def test_weights_import_s3_passes_and_becomes_a_fine_tunable_base(client, lab, clock):
    files = _model()
    uri = _upload(client, lab, "acme-small", files)
    r = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "acme-small", "source": "s3", "uri": uri, "kind": "full", "licence_id": "Apache-2.0",
        "files": [{"path": "model.safetensors", "sha256": wts.sha256(files["model.safetensors"])}, {"path": "config.json"}]})
    assert r.status_code == 201, r.text
    w = r.json()
    assert w["status"] == "imported" and all(c["passed"] for c in w["checks"]) and w["architecture"] == "Qwen2ForCausalLM"
    models = client.get("/v1/models", params=q(lab), headers=DEV).json()["items"]
    m = next(x for x in models if x["name"] == "acme-small")
    cat = client.get("/v1/inference/catalogue", params=q(lab), headers=DEV)
    assert cat.status_code == 200
    h = client.get("/v1/workloads/fine-tuning/hyperparameters", headers=DEV,
                   params=q(lab, base_model_version_id=w["model_version_id"], objective="sft", method="lora")).json()
    assert h["supported"] and h["base_model"] == "acme-small"
    ft = client.post("/v1/workloads/fine-tunes", params=q(lab), headers=DEV, json={
        "base_model_version_id": w["model_version_id"], "dataset_id": dataset(client, lab)["id"], "output_model_name": "acme-tuned"})
    assert ft.status_code == 201, ft.text
    assert m["id"] == w["model_id"]
    assert client.get(f"/v1/workloads/weights-imports/{w['id']}", params=q(lab), headers=DEV).json()["status"] == "imported"


def test_weights_import_refuses_pickle_hash_mismatch_and_needs_a_licence(client, lab):
    files = {**_model(), "pytorch_model.bin": b"\x80\x04\x95 pickled"}
    uri = _upload(client, lab, "pickled", files)
    r = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "pickled", "source": "s3", "uri": uri, "kind": "full", "licence_id": "MIT",
        "files": [{"path": p, "sha256": wts.sha256(b)} for p, b in files.items()]}).json()
    assert r["status"] == "refused" and r["model_id"] is None
    assert "pickle" in next(c for c in r["checks"] if c["check"] == "file_types")["detail"]
    files = _model()
    uri = _upload(client, lab, "tampered", files)
    r = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "tampered", "source": "s3", "uri": uri, "kind": "full", "licence_id": "MIT",
        "files": [{"path": "model.safetensors", "sha256": "0" * 64}, {"path": "config.json"}]}).json()
    assert r["status"] == "refused" and not next(c for c in r["checks"] if c["check"] == "sha256")["passed"]
    no_licence = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "nolic", "source": "s3", "uri": uri, "kind": "full", "files": [{"path": "model.safetensors"}]})
    assert no_licence.status_code == 422
    empty_licence = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "nolic", "source": "s3", "uri": uri, "kind": "full", "licence_id": "", "files": [{"path": "model.safetensors"}]})
    assert empty_licence.status_code == 422
    outside = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "outside", "source": "s3", "uri": "s3://console-datasets/other-org/x/", "kind": "full", "licence_id": "MIT",
        "files": [{"path": "model.safetensors"}]})
    assert outside.json()["error"]["code"] == "uri_outside_project"
    items = client.get("/v1/workloads/weights-imports", params=q(lab), headers=DEV).json()["items"]
    assert sorted(i["status"] for i in items) == ["refused", "refused"]


def test_weights_import_from_the_hub_pins_a_commit(client, lab):
    rev = "a" * 40
    adapter = {"adapter_model.safetensors": wts.build_safetensors({"a": ("BF16", [4, 8])}),
               "adapter_config.json": json.dumps({"peft_type": "LORA", "r": 8, "base_model_name_or_path": "Qwen/Qwen2.5-7B-Instruct"}).encode()}
    wa.get_hub().put("acme/support-lora", rev, adapter)
    no_rev = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "hub-lora", "source": "hf", "uri": "hf://acme/support-lora", "kind": "lora", "licence_id": "Apache-2.0"})
    assert no_rev.json()["error"]["code"] == "invalid_request"
    r = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "hub-lora", "source": "hf", "uri": "hf://acme/support-lora", "revision": rev, "kind": "lora", "licence_id": "Apache-2.0"})
    w = r.json()
    assert w["status"] == "imported", w["checks"] and w["base_model"] == "Qwen/Qwen2.5-7B-Instruct"
    missing = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "hub-2", "source": "hf", "uri": "hf://acme/none", "revision": rev, "kind": "lora", "licence_id": "MIT"})
    assert missing.status_code == 502


# ---- permissions and tenant isolation ----

def test_viewer_cannot_launch_or_import(client, lab):
    b = body(client, lab)
    assert client.post("/v1/workloads/fine-tunes", params=q(lab), json=b, headers=VIEWER).status_code == 403
    assert client.post("/v1/workloads/weights-imports/uploads", params=q(lab), headers=VIEWER,
                       json={"name": "x1", "files": ["a.safetensors"]}).status_code == 403
    assert client.get("/v1/workloads/fine-tuning/methods", params=q(lab), headers=VIEWER).status_code == 200


def test_tenant_isolation_for_every_new_resource(client, lab, rival, clock):
    ds = dataset(client, lab, "jsonl", name="big", rows=ROWS["jsonl"] * 20)["id"]
    ft = launch(client, lab, ds=ds, hyperparams={"checkpoint_every_steps": 50}, validation_split=0.1)
    clock.t += 30
    get(client, lab, ft["id"])
    cp = get(client, lab, ft["id"], "/checkpoints")["items"][0]
    files = _model()
    uri = _upload(client, lab, "mine", files)
    w = client.post("/v1/workloads/weights-imports", params=q(lab), headers=DEV, json={
        "name": "mine", "source": "s3", "uri": uri, "kind": "full", "licence_id": "MIT",
        "files": [{"path": "model.safetensors", "sha256": wts.sha256(files["model.safetensors"])}, {"path": "config.json"}]}).json()
    assert w["status"] == "imported", w
    for path in ["", "/metrics", "/checkpoints", "/logs", "/manifest"]:
        assert client.get(f"/v1/workloads/fine-tunes/{ft['id']}{path}", params=q(rival), headers=RIVAL).status_code == 404, path
        assert client.get(f"/v1/workloads/fine-tunes/{ft['id']}{path}", params=q(lab), headers=RIVAL).status_code == 404, path
    for path, payload in [(f"/checkpoints/{cp['id']}/register", None), (f"/checkpoints/{cp['id']}/deploy", {"endpoint_id": "x"}),
                          ("/resume", {"checkpoint_id": cp["id"]}), ("/cancel", None), ("/judge", {"judge_model": "llama-3.3-70b-instruct"})]:
        r = client.post(f"/v1/workloads/fine-tunes/{ft['id']}{path}", params=q(rival), headers=RIVAL, json=payload)
        assert r.status_code == 404, (path, r.text)
    assert client.get(f"/v1/workloads/weights-imports/{w['id']}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get("/v1/workloads/weights-imports", params=q(rival), headers=RIVAL).json()["items"] == []
    assert client.get("/v1/workloads/weights-imports", params=q(lab), headers=RIVAL).status_code == 404
    rival_ds = dataset(client, rival, "jsonl", name="theirs", headers=RIVAL)["id"]
    stolen = client.post("/v1/workloads/fine-tunes", params=q(rival), headers=RIVAL, json={
        "base_model_version_id": w["model_version_id"], "dataset_id": rival_ds, "output_model_name": "stolen"})
    assert stolen.status_code == 404, stolen.text                     # another organisation's imported model
    mine_ds = client.post("/v1/workloads/fine-tunes", params=q(rival), headers=RIVAL, json={
        "base_model_version_id": version_of(client, lab), "dataset_id": ds, "output_model_name": "stolen2"})
    assert mine_ds.status_code == 404
    with SessionLocal() as db:                                         # every recorded row carries the owner's organisation
        assert {r.organisation_id for r in db.query(TrainingMetric).all()} == {lab["organisation_id"]}
        assert {r.organisation_id for r in db.query(TrainingCheckpoint).all()} == {lab["organisation_id"]}
