"""Trainer configuration and Kubernetes manifests for one fine-tuning job (TRAINING_ADAPTER=k8s).

The job runs as a Kubeflow Trainer v2 `TrainJob` (trainer.kubeflow.org/v1alpha1) on the `torch-distributed`
ClusterTrainingRuntime, admitted by Kueue from the project's LocalQueue (`kueue.x-k8s.io/queue-name`). Kueue's
ResourceFlavor carries the GPU product node label, so the TrainJob itself does not pin nodes. The container is the
platform's trainer image, whose entrypoint `aicloud-train`:

1. reads the config bundle from `--config-uri` (this module's output, written to the run folder in object storage);
2. downloads the dataset(s) and, for distillation, has the teacher answer the prompts through the AI gateway;
3. converts the console's dataset formats to the trainer's and runs LLaMA-Factory (`llamafactory-cli train`, SFT,
   LoRA, QLoRA, full with DeepSpeed ZeRO-3, DPO, pre-training, vision-language) or TRL's GRPOTrainer (RFT);
4. uploads checkpoints, `trainer_log.jsonl` (numbers only) and `checkpoints.jsonl` to the run folder.

Framework pins (the trainer images are built from exactly these; docs/FINE-TUNING.md):
- LLaMA-Factory v0.9.5 (`hiyouga/LLaMA-Factory@v0.9.5 src/llamafactory/extras/env.py:22`); every rendered key is
  checked there (hparams/finetuning_args.py, model_args.py, data_args.py);
- TRL v1.20.0 (`huggingface/trl@v1.20.0 VERSION`); `ModelConfig.dtype` (trl/trainer/model_config.py:91) replaced
  `torch_dtype`, so the GRPO config writes `dtype`;
- Kubeflow Trainer v2.4.0 for the TrainJob fields.

Credentials are never in the spec: S3, Hugging Face and gateway keys come from Kubernetes Secrets by reference.
"""
import json

import yaml

from .. import config
from ..adapters.training import TrainingJobSpec
from .sizing import MAX_GPUS_PER_NODE

API = "trainer.kubeflow.org/v1alpha1"
GPU_RESOURCE = "nvidia.com/gpu"
CPU_PER_GPU, MEM_GI_PER_GPU = 12, 120
DEEPSPEED_ZERO3 = "/opt/llamafactory/examples/deepspeed/ds_z3_config.json"
STAGE = {"sft": "sft", "distillation": "sft", "vision_sft": "sft", "dpo": "dpo", "pretrain": "pt"}


def job_name(spec: TrainingJobSpec) -> str:
    return "ft-" + spec.job_id.replace("-", "")[:16]


def gpus_per_node(spec: TrainingJobSpec) -> int:
    return min(spec.gpu_count, MAX_GPUS_PER_NODE) if spec.num_nodes == 1 else spec.gpu_count // spec.num_nodes


def _micro(spec: TrainingJobSpec) -> int:
    return 1 if spec.objective in ("dpo", "rft", "vision_sft") else 2


def _accum(spec: TrainingJobSpec, per_step: int) -> int:
    return max(1, per_step // (_micro(spec) * max(spec.gpu_count, 1)))


def _model_path(spec: TrainingJobSpec) -> str:
    # Hugging Face ids are pulled by the trainer (with HF_TOKEN from a Secret); artifacts in object storage are copied
    # to the pod first by aicloud-train.
    return spec.base_model if not spec.base_model.startswith(("s3://", "mlflow", "runs:", "models:")) else "/workspace/base"


def llamafactory_config(spec: TrainingJobSpec) -> dict:
    hp = spec.hyperparams
    qlora = spec.method == "qlora"
    cfg: dict = {
        "model_name_or_path": _model_path(spec),
        "trust_remote_code": False,
        "stage": STAGE[spec.objective],
        "do_train": True,
        "finetuning_type": "full" if spec.method == "full" else "lora",
    }
    if qlora:
        cfg.update({"quantization_bit": 4, "quantization_method": "bnb", "quantization_type": "nf4", "double_quantization": True})
    if spec.method in ("lora", "qlora"):
        mods = hp.get("target_modules", ["all"])
        cfg.update({"lora_rank": hp["lora_rank"], "lora_alpha": hp["lora_alpha"], "lora_dropout": hp["lora_dropout"],
                    "lora_target": "all" if mods == ["all"] else ",".join(mods)})
    if spec.objective == "dpo":
        cfg.update({"pref_beta": hp["beta"], "pref_loss": hp["pref_loss"]})
    if spec.objective == "vision_sft":
        cfg.update({"freeze_vision_tower": True, "image_max_pixels": 1003520})
    cfg.update({
        "dataset_dir": "/workspace/data", "dataset": "train", "template": spec.template,
        "cutoff_len": hp["max_seq_length"], "preprocessing_num_workers": 16, "dataloader_num_workers": 4,
        "output_dir": "/workspace/output", "logging_steps": max(1, hp["checkpoint_every_steps"] // 10),
        "save_steps": hp["checkpoint_every_steps"], "plot_loss": False, "overwrite_output_dir": True,
        "save_only_model": False, "report_to": "none",
        "per_device_train_batch_size": _micro(spec), "gradient_accumulation_steps": _accum(spec, hp["batch_size"]),
        "learning_rate": hp["learning_rate"], "num_train_epochs": float(hp["epochs"]), "lr_scheduler_type": "cosine",
        "warmup_ratio": hp["warmup_ratio"], "bf16": True, "ddp_timeout": 180000000,
    })
    if hp.get("max_steps"):
        cfg["max_steps"] = hp["max_steps"]
    if spec.gpu_count > 1:
        cfg["deepspeed"] = DEEPSPEED_ZERO3
    if spec.validation_uri:
        cfg["eval_dataset"] = "validation"
    elif spec.validation_split:
        cfg["val_size"] = spec.validation_split
    if spec.validation_uri or spec.validation_split:
        cfg.update({"per_device_eval_batch_size": 1, "eval_strategy": "steps", "eval_steps": hp["checkpoint_every_steps"]})
    cfg["resume_from_checkpoint"] = "/workspace/resume" if spec.resume_from else None
    return cfg


def _sharegpt(columns: dict, **extra) -> dict:
    return {"formatting": "sharegpt", "columns": columns, **extra,
            "tags": {"role_tag": "role", "content_tag": "content", "user_tag": "user", "assistant_tag": "assistant",
                     "system_tag": "system"}}


def dataset_info(spec: TrainingJobSpec) -> dict:
    """LLaMA-Factory's dataset_info.json for the files aicloud-train writes after converting the console's formats."""
    if spec.objective == "pretrain":
        entry = {"columns": {"prompt": "text"}}
    elif spec.objective == "dpo":
        entry = _sharegpt({"messages": "messages", "chosen": "chosen", "rejected": "rejected"}, ranking=True)
    elif spec.objective == "vision_sft":
        entry = _sharegpt({"messages": "messages", "images": "images"})
    else:
        entry = _sharegpt({"messages": "messages"})
    out = {"train": {"file_name": "train.jsonl", **entry}}
    if spec.validation_uri:
        out["validation"] = {"file_name": "validation.jsonl", **entry}
    return out


LLAMAFACTORY_VERSION = "0.9.5"
TRL_VERSION = "1.20.0"


def trl_grpo_config(spec: TrainingJobSpec) -> dict:
    """TRL GRPOConfig and ModelConfig arguments (one YAML, as `trl grpo --config` reads them)."""
    hp = spec.hyperparams
    cfg: dict = {
        "model_name_or_path": _model_path(spec), "trust_remote_code": False, "dtype": "bfloat16",
        "dataset_name": "/workspace/data/train.jsonl", "output_dir": "/workspace/output",
        "learning_rate": hp["learning_rate"], "num_train_epochs": hp["epochs"], "lr_scheduler_type": "cosine",
        "warmup_ratio": hp["warmup_ratio"], "per_device_train_batch_size": hp["num_generations"],
        "gradient_accumulation_steps": max(1, hp["batch_size"] // (hp["num_generations"] * max(spec.gpu_count, 1))),
        "num_generations": hp["num_generations"], "beta": hp["kl_coef"], "max_completion_length": hp["max_completion_length"],
        "temperature": hp["temperature"], "use_vllm": True, "vllm_mode": "colocate", "bf16": True,
        "gradient_checkpointing": True, "logging_steps": 1, "save_steps": hp["checkpoint_every_steps"],
        "save_only_model": False, "report_to": "none",
        "reward_weights": [g["weight"] for g in (spec.reward or {}).get("graders", [])],
    }
    if hp.get("max_steps"):
        cfg["max_steps"] = hp["max_steps"]
    if spec.method == "lora":
        mods = hp.get("target_modules", ["all"])
        cfg.update({"use_peft": True, "lora_r": hp["lora_rank"], "lora_alpha": hp["lora_alpha"],
                    "lora_dropout": hp["lora_dropout"], "lora_target_modules": "all-linear" if mods == ["all"] else mods})
    if spec.gpu_count > 1:
        cfg["deepspeed"] = "/opt/trl/deepspeed/zero3.json"
    if spec.validation_uri:
        cfg.update({"eval_strategy": "steps", "eval_steps": hp["checkpoint_every_steps"]})
    cfg["resume_from_checkpoint"] = "/workspace/resume" if spec.resume_from else None
    return cfg


def bundle(spec: TrainingJobSpec) -> dict:
    """Everything aicloud-train needs, as one JSON document written to `<run_dir>/config.json`. URIs and numbers only."""
    framework = "trl-grpo" if spec.objective == "rft" else "llamafactory"
    out = {
        "job_id": spec.job_id, "framework": framework, "objective": spec.objective, "method": spec.method,
        "base_model": spec.base_model, "dataset": {"kind": spec.dataset_kind, "train_uri": spec.dataset_uri,
                                                   "validation_uri": spec.validation_uri, "validation_split": spec.validation_split},
        "output_uri": spec.output_uri, "run_dir": spec.run_dir, "resume_from": spec.resume_from,
        "merge_adapter": spec.method == "qlora",       # QLoRA results are merged into the bf16 base for serving
        "trainer": trl_grpo_config(spec) if framework == "trl-grpo" else llamafactory_config(spec),
    }
    if framework == "llamafactory":
        out["dataset_info"] = dataset_info(spec)
    if spec.reward:
        out["reward"] = spec.reward
        if any(g["type"] == "container" for g in spec.reward["graders"]):
            out["reward_service"] = f"http://{job_name(spec)}-grader.{spec.namespace}.svc:8080/grade"
    if spec.objective == "distillation":
        out["teacher"] = {"model": spec.teacher_model, "max_tokens": spec.hyperparams["teacher_max_tokens"],
                          "temperature": spec.hyperparams["teacher_temperature"], "gateway_url": config.GATEWAY_URL,
                          "api": "/v1/batches"}
    return out


def _secret_env(name: str, secret: str, key: str, optional: bool = False) -> dict:
    ref = {"name": secret, "key": key}
    if optional:
        ref["optional"] = True
    return {"name": name, "valueFrom": {"secretKeyRef": ref}}


def _labels(spec: TrainingJobSpec) -> dict:
    return {"app.kubernetes.io/managed-by": "console", "console/job-id": spec.job_id,
            "kueue.x-k8s.io/queue-name": spec.queue, "kueue.x-k8s.io/priority-class": "normal"}


def trainjob(spec: TrainingJobSpec, config_uri: str) -> dict:
    gpn = gpus_per_node(spec)
    image = config.TRAINING_IMAGE_TRL if spec.objective == "rft" else config.TRAINING_IMAGE_LLAMAFACTORY
    env = [
        {"name": "FORCE_TORCHRUN", "value": "1"},
        {"name": "NCCL_DEBUG", "value": "WARN"},
        {"name": "S3_ENDPOINT_URL", "value": config.S3_ENDPOINT_URL},
        _secret_env("AWS_ACCESS_KEY_ID", config.TRAINING_S3_SECRET, "AWS_ACCESS_KEY_ID"),
        _secret_env("AWS_SECRET_ACCESS_KEY", config.TRAINING_S3_SECRET, "AWS_SECRET_ACCESS_KEY"),
        _secret_env("HF_TOKEN", config.TRAINING_HF_SECRET, "HF_TOKEN", optional=True),
    ]
    if spec.objective == "distillation" or any(g["type"] == "llm_judge" for g in (spec.reward or {}).get("graders", [])):
        env.append(_secret_env("AICLOUD_API_KEY", config.TRAINING_GATEWAY_SECRET, "API_KEY"))
    n = max(gpn, 1)
    resources = {"limits": {GPU_RESOURCE: gpn, "cpu": CPU_PER_GPU * n, "memory": f"{MEM_GI_PER_GPU * n}Gi"},
                 "requests": {GPU_RESOURCE: gpn, "cpu": CPU_PER_GPU * n, "memory": f"{MEM_GI_PER_GPU * n}Gi"}}
    return {
        "apiVersion": API, "kind": "TrainJob",
        "metadata": {"name": job_name(spec), "namespace": spec.namespace, "labels": _labels(spec)},
        "spec": {
            "suspend": True,
            "runtimeRef": {"apiGroup": "trainer.kubeflow.org", "kind": "ClusterTrainingRuntime", "name": config.TRAINING_RUNTIME},
            "trainer": {"image": image, "command": ["aicloud-train"], "args": ["--config-uri", config_uri],
                        "numNodes": spec.num_nodes, "resourcesPerNode": resources, "env": env},
        },
    }


def grader_manifests(spec: TrainingJobSpec) -> list[dict]:
    """The customer's grader container (RFT): a Deployment and Service next to the job, with no egress."""
    graders = [g for g in (spec.reward or {}).get("graders", []) if g["type"] == "container"]
    if not graders:
        return []
    name, ns = f"{job_name(spec)}-grader", spec.namespace
    labels = {"app.kubernetes.io/managed-by": "console", "console/job-id": spec.job_id, "console/role": "grader"}
    g = graders[0]
    return [
        {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name, "namespace": ns, "labels": labels},
         "spec": {"replicas": 1, "selector": {"matchLabels": {"console/job-id": spec.job_id, "console/role": "grader"}},
                  "template": {"metadata": {"labels": labels},
                               "spec": {"automountServiceAccountToken": False,
                                        "containers": [{"name": "grader", "image": g["image"], "ports": [{"containerPort": 8080}],
                                                        "env": [{"name": "GRADER_TIMEOUT_SECONDS", "value": str(g["timeout_seconds"])}],
                                                        "resources": {"limits": {"cpu": "2", "memory": "4Gi"}},
                                                        "securityContext": {"runAsNonRoot": True, "allowPrivilegeEscalation": False,
                                                                            "readOnlyRootFilesystem": True}}]}}}},
        {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": ns, "labels": labels},
         "spec": {"selector": {"console/job-id": spec.job_id, "console/role": "grader"}, "ports": [{"port": 8080, "targetPort": 8080}]}},
        {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": {"name": name, "namespace": ns, "labels": labels},
         "spec": {"podSelector": {"matchLabels": {"console/job-id": spec.job_id, "console/role": "grader"}},
                  "policyTypes": ["Ingress", "Egress"], "egress": [],
                  "ingress": [{"from": [{"podSelector": {"matchLabels": {"console/job-id": spec.job_id}}}]}]}},
    ]


def manifests(spec: TrainingJobSpec, config_uri: str) -> list[dict]:
    return grader_manifests(spec) + [trainjob(spec, config_uri)]


def config_uri(spec: TrainingJobSpec) -> str:
    return f"{spec.run_dir}/config.json"


def render(spec: TrainingJobSpec) -> dict:
    """What the console shows and the k8s adapter applies: the bundle and the manifests, plus both as text."""
    b = bundle(spec)
    m = manifests(spec, config_uri(spec))
    return {"config": b, "manifests": m, "config_json": json.dumps(b, indent=2, sort_keys=True),
            "manifests_yaml": yaml.safe_dump_all(m, sort_keys=False)}
