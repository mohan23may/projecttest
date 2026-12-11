"""Fine-tuning building blocks (docs/FINE-TUNING.md): dataset validators, method x model support, hyperparameter
defaults and ranges, sizing, reward graders, trainer configuration and TrainJob manifests (golden files), cost through
the billing adapter, and the weights-import checks. No HTTP here; test_finetuning_api.py drives the routes."""
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.adapters.billing import MockBilling
from app.adapters.training import TrainingJobSpec
from app.finetuning import cost, hyperparams as hpm, methods, reward as rwd, sizing, trainer, weights as wts
from app.services.datasets import validate_jsonl

FIX = Path(__file__).parent / "fixtures" / "finetuning"
PREFIX = "s3://console-datasets/ORG/PROJ/"
B = methods.BASE_MODELS


def lines(name):
    return (FIX / "datasets" / name).read_text().splitlines()


# ---- dataset validators ----

@pytest.mark.parametrize("kind", ["chat", "preference", "prompts", "text", "multimodal"])
def test_good_fixture_validates(kind):
    exists = (lambda uri: True) if kind == "multimodal" else None
    r = validate_jsonl(lines(f"{kind}_good.jsonl"), kind, PREFIX, exists)
    assert r["error_count"] == 0, r["errors"]
    assert r["valid_rows"] == len(lines(f"{kind}_good.jsonl")) and r["kind"] == kind
    assert r["token_estimate"] > 0 and r["max_row_tokens"] <= r["token_estimate"] and r["avg_row_tokens"] > 0


@pytest.mark.parametrize("kind,expected", [
    ("chat", ["no assistant message to learn from", "invalid JSON", "each message needs a role and string content",
              "expected `messages`, `prompt` and `completion`, or `text`"]),
    ("preference", ["`chosen` and `rejected` are the same", "`chosen` and `rejected` must each be a non-empty string or an assistant message",
                    "expected `prompt` or `messages`", "`chosen` and `rejected` must each be a non-empty string or an assistant message"]),
    ("prompts", ["the last message must be the user's turn to answer", "prompt is empty", "`reference` must be a string or a number",
                 "expected `prompt` or `messages`"]),
    ("text", ["expected `text`, a non-empty string", "expected `text`, a non-empty string", "not a JSON object"]),
    ("multimodal", ["no image in the conversation", "image URIs must be under the project's own storage prefix",
                    "images must be .png, .jpg, .jpeg, .webp", "an image is not in storage", "no assistant message to learn from"]),
])
def test_bad_fixture_lists_each_line(kind, expected):
    exists = (lambda uri: not uri.endswith("missing.png")) if kind == "multimodal" else None
    r = validate_jsonl(lines(f"{kind}_bad.jsonl"), kind, PREFIX, exists)
    assert r["valid_rows"] == 0 and r["error_count"] == len(expected)
    assert [e["reason"] for e in r["errors"]] == expected
    assert [e["line"] for e in r["errors"]] == list(range(1, len(expected) + 1))


def test_validation_keeps_no_content():
    r = validate_jsonl(lines("preference_good.jsonl"), "preference")
    text = json.dumps(r)
    assert "fee" not in text.lower() and "overdraft" not in text.lower()
    assert r["shape"] == {"pair": 2}
    p = validate_jsonl(lines("prompts_good.jsonl"), "prompts")
    assert p["shape"] == {"with_reference": 2, "without_reference": 1}


# ---- method x model support ----

def test_support_matrix():
    llama8, llama70, gptoss, vl = B["llama-3.1-8b-instruct"], B["llama-3.3-70b-instruct"], B["gpt-oss-20b"], B["qwen2.5-vl-7b-instruct"]
    for o in ("sft", "dpo", "pretrain"):
        assert methods.support(llama8, o, "lora") is None
    assert methods.support(llama8, "sft", "qlora") is None and methods.support(llama8, "rft", "full") is None
    assert "image" in methods.support(llama8, "vision_sft", "lora")
    assert methods.support(vl, "vision_sft", "lora") is None and methods.support(vl, "vision_sft", "full") is None
    assert methods.support(vl, "dpo", "lora") is not None
    assert "mixture-of-experts" in methods.support(gptoss, "sft", "full")
    assert methods.support(gptoss, "dpo", "lora") is None and methods.support(gptoss, "rft", "lora") is not None
    assert "LoRA" in methods.support(llama70, "rft", "full") and methods.support(llama70, "rft", "lora") is None
    assert "student" in methods.support(llama70, "distillation", "lora")
    assert methods.support(llama8, "rft", "qlora") is not None and methods.support(llama8, "pretrain", "qlora") is not None
    cat = methods.catalogue()
    vision = next(o for o in cat["objectives"] if o["key"] == "vision_sft")
    assert vision["base_models"] == ["qwen2.5-vl-7b-instruct"]
    rft = next(o for o in cat["objectives"] if o["key"] == "rft")
    assert "gpt-oss-20b" not in rft["base_models"] and "llama-3.3-70b-instruct" in rft["base_models"]
    unknown = methods.BaseSpec("x", "x", "BertModel", 0.1, 768, 12, 30522)
    assert "not supported" in methods.support(unknown, "sft", "lora")


# ---- hyperparameters ----

def test_defaults_per_method_and_size():
    small, large = B["qwen2.5-0.5b-instruct"], B["llama-3.3-70b-instruct"]
    lora = hpm.defaults("sft", "lora", small)
    assert lora["learning_rate"] == 2e-4 and lora["lora_rank"] == 16 and lora["lora_alpha"] == 32 and lora["target_modules"] == ["all"]
    assert hpm.defaults("sft", "lora", large)["learning_rate"] == 1e-4 and hpm.defaults("sft", "lora", large)["lora_rank"] == 32
    full = hpm.defaults("sft", "full", small)
    assert full["learning_rate"] == 1e-5 and "lora_rank" not in full
    dpo = hpm.defaults("dpo", "lora", small)
    assert dpo["beta"] == 0.1 and dpo["pref_loss"] == "sigmoid" and dpo["learning_rate"] == 5e-5
    rft = hpm.defaults("rft", "lora", small)
    assert rft["num_generations"] == 8 and rft["kl_coef"] == 0.04 and rft["batch_size"] % rft["num_generations"] == 0
    assert hpm.defaults("distillation", "lora", small)["teacher_max_tokens"] == 1024
    quick = hpm.defaults("sft", "lora", small, "quick")
    assert quick["max_steps"] == 50 and quick["epochs"] == 1


def test_hyperparameter_validation():
    spec = B["llama-3.1-8b-instruct"]
    hp = hpm.resolve("dpo", "lora", spec, {"beta": 0.2, "epochs": 1})
    assert hp["beta"] == 0.2 and hp["epochs"] == 1 and hp["lora_rank"] == 16
    with pytest.raises(hpm.HyperparamError) as e:
        hpm.resolve("sft", "full", spec, {"lora_rank": 8, "learning_rate": 1.0, "epochs": 2.5, "bogus": 1, "beta": 0.1})
    errs = {x["field"]: x["reason"] for x in e.value.errors}
    assert set(errs) == {"lora_rank", "learning_rate", "epochs", "bogus", "beta"}
    assert "not used by" in errs["lora_rank"] and "from" in errs["learning_rate"] and "whole number" in errs["epochs"]
    with pytest.raises(hpm.HyperparamError):
        hpm.resolve("rft", "lora", spec, {"batch_size": 10, "num_generations": 8})
    with pytest.raises(hpm.HyperparamError):
        hpm.resolve("sft", "lora", spec, {"target_modules": ["all", "q_proj"]})
    with pytest.raises(hpm.HyperparamError):
        hpm.resolve("sft", "lora", B["mistral-7b-instruct-v0.3"], {"max_seq_length": 65536})
    with pytest.raises(hpm.HyperparamError):
        hpm.resolve("sft", "lora", spec, {"lora_alpha": 2, "lora_rank": 64})
    assert hpm.resolve("sft", "lora", spec, {"target_modules": ["q_proj", "v_proj"]})["target_modules"] == ["q_proj", "v_proj"]
    assert {f["key"] for f in hpm.fields_for("rft", "full")} >= {"num_generations", "kl_coef"}
    assert "lora_rank" not in {f["key"] for f in hpm.fields_for("rft", "full")}


# ---- sizing ----

def test_sizing():
    hp = hpm.defaults("sft", "lora", B["llama-3.1-8b-instruct"])
    p = sizing.plan(B["llama-3.1-8b-instruct"], "sft", "lora", hp, "H100")
    assert p["min_gpus"] == 1 and p["num_nodes"] == 1 and p["strategy"] == "single_gpu"
    full8 = sizing.plan(B["llama-3.1-8b-instruct"], "sft", "full", hpm.defaults("sft", "full", B["llama-3.1-8b-instruct"]), "H200")
    assert full8["min_gpus"] == 2 and full8["strategy"] == "deepspeed_zero3"
    hp70 = hpm.defaults("sft", "full", B["llama-3.3-70b-instruct"])
    full70 = sizing.plan(B["llama-3.3-70b-instruct"], "sft", "full", hp70, "H100")
    assert full70["min_gpus"] == 24 and full70["num_nodes"] == 3 and full70["gpus_per_node"] == 8
    q70 = sizing.plan(B["llama-3.3-70b-instruct"], "sft", "qlora", hpm.defaults("sft", "qlora", B["llama-3.3-70b-instruct"]), "H100")
    l70 = sizing.plan(B["llama-3.3-70b-instruct"], "sft", "lora", hpm.defaults("sft", "lora", B["llama-3.3-70b-instruct"]), "H100")
    assert q70["min_gpus"] == 1 and l70["min_gpus"] == 4 and q70["memory_gb"]["total"] < l70["memory_gb"]["total"]
    dpo = sizing.memory_gb(B["llama-3.1-8b-instruct"], "dpo", "full", hpm.defaults("dpo", "full", B["llama-3.1-8b-instruct"]))
    sft = sizing.memory_gb(B["llama-3.1-8b-instruct"], "sft", "full", hpm.defaults("sft", "full", B["llama-3.1-8b-instruct"]))
    assert dpo["weights_and_optimizer"] > sft["weights_and_optimizer"]           # the reference model
    rft = sizing.memory_gb(B["llama-3.1-8b-instruct"], "rft", "lora", hpm.defaults("rft", "lora", B["llama-3.1-8b-instruct"]))
    assert rft["rollout_engine"] > 0
    assert sizing.layout(4) == (1, 4) and sizing.layout(24) == (3, 8)
    with pytest.raises(sizing.SizingError):
        sizing.layout(12)
    with pytest.raises(sizing.SizingError):
        sizing.plan(B["llama-3.1-8b-instruct"], "sft", "lora", hp, "A100")
    big = methods.BaseSpec("huge", "x", "LlamaForCausalLM", 900, 16384, 120, 128256)
    with pytest.raises(sizing.SizingError):
        sizing.plan(big, "sft", "full", hpm.defaults("sft", "full", big), "H100")


def test_steps_tokens_and_hours():
    spec = B["llama-3.1-8b-instruct"]
    hp = hpm.defaults("sft", "lora", spec)
    assert sizing.total_steps("sft", hp, 1000) == 63 * 3
    assert sizing.total_steps("sft", {**hp, "max_steps": 50}, 1000) == 50
    rft = hpm.defaults("rft", "lora", spec)
    assert sizing.total_steps("rft", rft, 100) == 50
    t = sizing.training_tokens("sft", hp, 1000, 500)
    assert t == 1000 * 500 * 3
    assert sizing.training_tokens("rft", rft, 100, 200) > sizing.training_tokens("sft", {**hp, "epochs": 1}, 100, 200)
    h1 = sizing.gpu_hours(spec, "sft", "lora", "H100", 1, t)
    assert h1 > sizing.gpu_hours(spec, "sft", "lora", "B200", 1, t)
    assert sizing.gpu_hours(spec, "sft", "qlora", "H100", 1, t) > h1


# ---- reward graders ----

def test_reward_spec_and_graders():
    judges = {"llama-3.3-70b-instruct"}
    spec = rwd.validate({"graders": [
        {"type": "exact_match", "weight": 2}, {"type": "regex", "pattern": r"^\d+$"},
        {"type": "json_schema", "schema": {"type": "object", "required": ["account"]}},
        {"type": "numeric", "tolerance": 0.01, "relative": True},
        {"type": "llm_judge", "model": "llama-3.3-70b-instruct", "rubric": "Score 1 if polite and correct."},
        {"type": "container", "image": "registry.example/acme/grader@sha256:" + "a" * 64}]}, judges)
    assert [g["type"] for g in spec["graders"]][:2] == ["exact_match", "regex"] and rwd.needs_reference(spec)
    em, rx, js, num = spec["graders"][:4]
    assert rwd.grade(em, " 51 ", 51) == 1.0 and rwd.grade(em, "fifty", 51) == 0.0
    assert rwd.grade(rx, "123", None) == 1.0 and rwd.grade(rx, "12a", None) == 0.0
    assert rwd.grade(js, '{"account": "x"}') == 1.0 and rwd.grade(js, "{}") == 0.0 and rwd.grade(js, "nope") == 0.0
    assert rwd.grade(num, "The answer is 100.5", 100) == 1.0 and rwd.grade(num, "about 120", 100) == 0.0
    assert rwd.reward({"graders": [em, rx]}, [1.0, 0.0]) == pytest.approx(2 / 3)
    stored = rwd.stored(spec, {4: ("s3://b/r.txt", "f" * 64)})
    assert "rubric" not in json.dumps(stored).replace("rubric_uri", "").replace("rubric_sha256", "")
    for bad in [{"graders": []}, {"graders": [{"type": "regex", "pattern": "("}]},
                {"graders": [{"type": "llm_judge", "model": "unknown", "rubric": "long enough rubric"}]},
                {"graders": [{"type": "container", "image": "registry.example/acme/grader:latest"}]},
                {"graders": [{"type": "json_schema", "schema": {"type": "not-a-type"}}]},
                {"graders": [{"type": "exact_match", "weight": 0}]}]:
        with pytest.raises(rwd.RewardError):
            rwd.validate(bad, judges)


# ---- trainer configuration and TrainJob manifests (golden files) ----

def _spec(objective, method, base, gpus, nodes=1, **extra):
    s = B[base]
    hp = hpm.defaults(objective, method, s)
    return TrainingJobSpec("org-1", "proj-1", "00000000-0000-4000-8000-0000000000ab", f"hf://{s.hf_id}".removeprefix("hf://"),
                           "s3://console-datasets/org-1/proj-1/datasets/d1.jsonl", method, hp, "H100", gpus,
                           "s3://console-artifacts/org-1/proj-1/jobs/j1/adapter", objective=objective,
                           dataset_kind=methods.OBJECTIVES[objective]["dataset_format"], num_nodes=nodes, total_steps=200,
                           namespace="p-proj1", queue="default", template=s.template,
                           run_dir="s3://console-artifacts/org-1/proj-1/jobs/j1", params_b=s.params_b, **extra)


REWARD = rwd.stored(rwd.validate({"graders": [
    {"type": "numeric", "tolerance": 0.01}, {"type": "llm_judge", "model": "llama-3.3-70b-instruct", "rubric": "Score correctness."},
    {"type": "container", "image": "registry.example/acme/grader@sha256:" + "b" * 64, "timeout_seconds": 20}]},
    {"llama-3.3-70b-instruct"}), {1: ("s3://console-artifacts/org-1/proj-1/jobs/j1/reward/rubric-1.txt", "c" * 64)})

CASES = {
    "sft-lora": lambda: _spec("sft", "lora", "llama-3.1-8b-instruct", 1, validation_split=0.1),
    "sft-qlora-70b": lambda: _spec("sft", "qlora", "llama-3.3-70b-instruct", 1),
    "sft-full-70b-multinode": lambda: _spec("sft", "full", "llama-3.3-70b-instruct", 16, 2),
    "dpo-lora": lambda: _spec("dpo", "lora", "qwen2.5-7b-instruct", 1,
                              validation_uri="s3://console-datasets/org-1/proj-1/datasets/v1.jsonl"),
    "rft-lora": lambda: _spec("rft", "lora", "qwen2.5-7b-instruct", 2, reward=REWARD),
    "distillation-lora": lambda: _spec("distillation", "lora", "qwen2.5-1.5b-instruct", 1, teacher_model="llama-3.3-70b-instruct"),
    "pretrain-full": lambda: _spec("pretrain", "full", "qwen2.5-0.5b-instruct", 1),
    "vision-sft-lora": lambda: _spec("vision_sft", "lora", "qwen2.5-vl-7b-instruct", 1),
    "sft-lora-resume": lambda: _spec("sft", "lora", "llama-3.1-8b-instruct", 1, resume_from="s3://console-artifacts/org-1/proj-1/jobs/j0/checkpoints/checkpoint-100", resume_step=100),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_manifest_golden(case):
    r = trainer.render(CASES[case]())
    text = "# config.json\n" + r["config_json"] + "\n---\n" + r["manifests_yaml"]
    path = FIX / "manifests" / f"{case}.yaml"
    if os.getenv("UPDATE_GOLDEN") == "1" or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert text == path.read_text(), f"{case} changed; rerun with UPDATE_GOLDEN=1 if intended"


def test_manifest_rules():
    for case, make in CASES.items():
        spec = make()
        r = trainer.render(spec)
        tj = r["manifests"][-1]
        assert tj["apiVersion"] == "trainer.kubeflow.org/v1alpha1" and tj["kind"] == "TrainJob" and tj["spec"]["suspend"] is True
        assert tj["metadata"]["labels"]["kueue.x-k8s.io/queue-name"] == "default"
        assert tj["spec"]["runtimeRef"] == {"apiGroup": "trainer.kubeflow.org", "kind": "ClusterTrainingRuntime", "name": "torch-distributed"}
        t = tj["spec"]["trainer"]
        assert t["numNodes"] == spec.num_nodes and t["resourcesPerNode"]["limits"]["nvidia.com/gpu"] == spec.gpu_count // spec.num_nodes
        for e in t["env"]:                        # credentials only by Secret reference
            if any(w in e["name"] for w in ("SECRET", "TOKEN", "KEY")):
                assert "value" not in e and "secretKeyRef" in e["valueFrom"]
        dumped = json.dumps(r["config"])
        assert "Score correctness" not in dumped and "AKIA" not in dumped
        assert r["config"]["trainer"]["trust_remote_code"] is False
    multi = trainer.render(CASES["sft-full-70b-multinode"]())
    assert multi["config"]["trainer"]["deepspeed"].endswith("ds_z3_config.json")
    q = trainer.render(CASES["sft-qlora-70b"]())["config"]
    assert q["trainer"]["quantization_bit"] == 4 and q["trainer"]["quantization_type"] == "nf4" and q["merge_adapter"] is True
    dpo = trainer.render(CASES["dpo-lora"]())["config"]
    assert dpo["trainer"]["stage"] == "dpo" and dpo["trainer"]["pref_beta"] == 0.1 and dpo["dataset_info"]["train"]["ranking"] is True
    assert dpo["trainer"]["eval_dataset"] == "validation"
    rft = trainer.render(CASES["rft-lora"]())
    assert rft["config"]["framework"] == "trl-grpo" and rft["config"]["trainer"]["num_generations"] == 8
    assert rft["config"]["trainer"]["beta"] == 0.04 and rft["config"]["trainer"]["use_vllm"] is True
    kinds = [m["kind"] for m in rft["manifests"]]
    assert kinds == ["Deployment", "Service", "NetworkPolicy", "TrainJob"]
    assert rft["manifests"][2]["spec"]["egress"] == []
    assert any(e["name"] == "AICLOUD_API_KEY" for e in rft["manifests"][-1]["spec"]["trainer"]["env"])
    assert trainer.render(CASES["pretrain-full"]())["config"]["trainer"]["stage"] == "pt"
    assert trainer.render(CASES["vision-sft-lora"]())["config"]["dataset_info"]["train"]["columns"]["images"] == "images"
    assert trainer.render(CASES["sft-lora-resume"]())["config"]["trainer"]["resume_from_checkpoint"] == "/workspace/resume"
    assert trainer.render(CASES["distillation-lora"]())["config"]["teacher"]["model"] == "llama-3.3-70b-instruct"
    assert yaml.safe_load_all(trainer.render(CASES["sft-lora"]())["manifests_yaml"])


# ---- cost through the billing adapter ----

def test_cost_estimate_uses_billing_rate_card():
    billing = MockBilling()
    e = cost.estimate(billing, "org-1", "H100", 10.0, 5_000_000)
    assert e["lines"][0]["sku"] == "gpu.H100.training" and e["lines"][0]["unit_price"] == 2.60
    assert e["total"] == 26.0 and e["per_million_training_tokens"] == pytest.approx(5.2)
    billing.set_contract_price("org-1", "gpu.H100.training", Decimal("2.00"))
    e2 = cost.estimate(billing, "org-1", "H100", 10.0, 5_000_000, teacher_tokens=(1_000_000, 2_000_000))
    assert e2["lines"][0]["amount"] == 20.0 and e2["lines"][0]["contract"] is True
    assert [l["sku"] for l in e2["lines"]] == ["gpu.H100.training", "serverless.input_tokens", "serverless.output_tokens"]
    assert e2["total"] == pytest.approx(20.0 + 0.20 + 1.20)
    assert cost.actual(billing, "org-1", "H100", 7200)["amount"] == 4.0


# ---- weights import checks ----

def _model_files(arch="LlamaForCausalLM"):
    st = wts.build_safetensors({"model.embed_tokens.weight": ("BF16", [64, 16]), "lm_head.weight": ("BF16", [64, 16])})
    cfg = json.dumps({"architectures": [arch], "hidden_size": 16, "num_hidden_layers": 2, "vocab_size": 64}).encode()
    return {"model.safetensors": st, "config.json": cfg, "tokenizer.json": b"{}"}


def _files(d, pins=True, **override):
    return [{"path": p, "data": b, "pinned": wts.sha256(b) if pins and p.endswith(".safetensors") else None, "hub_sha256": None, **override.get(p, {})}
            for p, b in d.items()]


def test_weights_import_passes_safetensors_with_pins():
    r = wts.inspect(_files(_model_files()), "full", "Apache-2.0", 64)
    assert r["passed"], r["checks"]
    assert r["architecture"] == "LlamaForCausalLM" and r["params_b"] == round(2048 / 1e9, 3) and r["spec"]["layers"] == 2
    assert all(f["sha256"] for f in r["files"])


def test_weights_import_refuses_pickle_by_name_and_content():
    d = _model_files()
    d["pytorch_model.bin"] = b"\x80\x04\x95fake pickle"
    r = wts.inspect(_files(d), "full", "Apache-2.0", 64)
    c = {x["check"]: x for x in r["checks"]}
    assert not r["passed"] and not c["file_types"]["passed"] and "pickle" in c["file_types"]["detail"]
    disguised = _model_files()
    disguised["model.safetensors"] = b"\x80\x05\x95pickle in disguise"
    r = wts.inspect(_files(disguised), "full", "Apache-2.0", 64)
    assert not r["passed"] and "pickle content" in {x["check"]: x for x in r["checks"]}["file_types"]["detail"]
    zipped = _model_files()
    zipped["weights.pt"] = b"PK\x03\x04torch zip"
    assert not wts.inspect(_files(zipped), "full", "Apache-2.0", 64)["passed"]


def test_weights_import_refuses_hash_mismatch_and_unpinned_weights():
    d = _model_files()
    r = wts.inspect(_files(d, **{"model.safetensors": {"pinned": "0" * 64}}), "full", "Apache-2.0", 64)
    c = {x["check"]: x for x in r["checks"]}
    assert not r["passed"] and "mismatch" in c["sha256"]["detail"]
    hub = _files(d, pins=False, **{"model.safetensors": {"hub_sha256": "1" * 64}})
    assert not wts.inspect(hub, "full", "Apache-2.0", 64)["passed"]
    unpinned = wts.inspect(_files(d, pins=False), "full", "Apache-2.0", 64)
    assert not unpinned["passed"] and "without a pinned hash" in {x["check"]: x for x in unpinned["checks"]}["sha256"]["detail"]


def test_weights_import_needs_licence_architecture_and_valid_header():
    d = _model_files()
    r = wts.inspect(_files(d), "full", "", 64)
    assert not r["passed"] and {x["check"]: x["passed"] for x in r["checks"]}["licence"] is False
    bert = wts.inspect(_files(_model_files("BertForMaskedLM")), "full", "MIT", 64)
    assert not bert["passed"] and "not one of" in {x["check"]: x for x in bert["checks"]}["architecture"]["detail"]
    broken = _model_files()
    broken["model.safetensors"] = broken["model.safetensors"][:-10]
    b = wts.inspect(_files(broken), "full", "MIT", 64)
    assert not b["passed"] and not {x["check"]: x["passed"] for x in b["checks"]}["safetensors_header"]
    assert wts.safetensors_header(b"\x05")[1] and wts.safetensors_header(b"\xff" * 8 + b"{}")[1]


def test_lora_adapter_import_checks_base_and_rank():
    st = wts.build_safetensors({"base_model.model.layers.0.q_proj.lora_A.weight": ("BF16", [16, 64])})

    def adapter(base, r):
        return {"adapter_model.safetensors": st,
                "adapter_config.json": json.dumps({"peft_type": "LORA", "r": r, "base_model_name_or_path": base}).encode()}
    ok = wts.inspect(_files(adapter("meta-llama/Llama-3.1-8B-Instruct", 16)), "lora", "Llama 3.1 Community License", 64)
    assert ok["passed"] and ok["base_model"] == "meta-llama/Llama-3.1-8B-Instruct"
    assert not wts.inspect(_files(adapter("someone/unknown", 16)), "lora", "MIT", 64)["passed"]
    assert not wts.inspect(_files(adapter("meta-llama/Llama-3.1-8B-Instruct", 128)), "lora", "MIT", 64)["passed"]


def test_trainer_framework_pins_and_trl_dtype():
    """TRL v1.20.0 ModelConfig has `dtype`, not `torch_dtype` (trl/trainer/model_config.py:91); images carry the pins."""
    from app import config
    r = trainer.render(CASES["rft-lora"]())
    cfg = json.loads(r["config_json"])
    text = json.dumps(cfg)
    assert '"dtype": "bfloat16"' in text and "torch_dtype" not in text
    assert config.TRAINING_IMAGE_TRL.endswith(":" + trainer.TRL_VERSION) and trainer.TRL_VERSION == "1.20.0"
    assert config.TRAINING_IMAGE_LLAMAFACTORY.endswith(":" + trainer.LLAMAFACTORY_VERSION)
    assert trainer.LLAMAFACTORY_VERSION == "0.9.5"
    assert r["manifests"][-1]["spec"]["trainer"]["image"] == config.TRAINING_IMAGE_TRL
