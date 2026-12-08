"""Hyperparameters: the fields each objective and method use, their allowed ranges, and presets.

`recommended` follows the published defaults of the trainers (LLaMA-Factory examples and TRL's GRPOConfig, see
docs/FINE-TUNING.md) adjusted by model size: smaller learning rates for full fine-tuning and for larger models. `quick`
is a short run to check that data and settings work before paying for a full one.
"""
from .methods import METHODS, OBJECTIVES, BaseSpec

TARGET_MODULES = ("all", "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj")

# field -> (type, min, max, applies to: "all" | objective names | method names)
FIELDS: dict[str, dict] = {
    "epochs": {"type": "int", "min": 1, "max": 20, "applies": "all", "label": "Epochs"},
    "learning_rate": {"type": "float", "min": 1e-7, "max": 1e-2, "applies": "all", "label": "Learning rate"},
    "batch_size": {"type": "int", "min": 1, "max": 512, "applies": "all", "label": "Global batch size"},
    "max_seq_length": {"type": "int", "min": 128, "max": 131072, "applies": "all", "label": "Max sequence length"},
    "warmup_ratio": {"type": "float", "min": 0.0, "max": 0.5, "applies": "all", "label": "Warm-up ratio"},
    "max_steps": {"type": "int", "min": 0, "max": 1_000_000, "applies": "all", "label": "Max steps (0: all epochs)"},
    "checkpoint_every_steps": {"type": "int", "min": 10, "max": 100_000, "applies": "all", "label": "Checkpoint every N steps"},
    "lora_rank": {"type": "int", "min": 1, "max": 256, "applies": ["lora", "qlora"], "label": "LoRA rank"},
    "lora_alpha": {"type": "int", "min": 1, "max": 512, "applies": ["lora", "qlora"], "label": "LoRA alpha"},
    "lora_dropout": {"type": "float", "min": 0.0, "max": 0.5, "applies": ["lora", "qlora"], "label": "LoRA dropout"},
    "target_modules": {"type": "modules", "applies": ["lora", "qlora"], "label": "Target modules", "choices": list(TARGET_MODULES)},
    "beta": {"type": "float", "min": 0.01, "max": 1.0, "applies": ["dpo"], "label": "DPO beta"},
    "pref_loss": {"type": "choice", "choices": ["sigmoid", "orpo", "simpo"], "applies": ["dpo"], "label": "Preference loss"},
    "num_generations": {"type": "int", "min": 2, "max": 64, "applies": ["rft"], "label": "Generations per prompt"},
    "kl_coef": {"type": "float", "min": 0.0, "max": 1.0, "applies": ["rft"], "label": "KL coefficient (beta)"},
    "max_completion_length": {"type": "int", "min": 16, "max": 16384, "applies": ["rft"], "label": "Max completion tokens"},
    "temperature": {"type": "float", "min": 0.1, "max": 2.0, "applies": ["rft"], "label": "Rollout temperature"},
    "teacher_max_tokens": {"type": "int", "min": 16, "max": 16384, "applies": ["distillation"], "label": "Teacher max tokens"},
    "teacher_temperature": {"type": "float", "min": 0.0, "max": 2.0, "applies": ["distillation"], "label": "Teacher temperature"},
}
PRESETS = ("recommended", "quick")


class HyperparamError(ValueError):
    def __init__(self, errors: list[dict]):
        super().__init__("; ".join(f"{e['field']}: {e['reason']}" for e in errors))
        self.errors = errors


def applies(field: str, objective: str, method: str) -> bool:
    a = FIELDS[field]["applies"]
    return a == "all" or objective in a or method in a


def fields_for(objective: str, method: str) -> list[dict]:
    return [{"key": k, **{x: v for x, v in f.items() if x != "applies"}} for k, f in FIELDS.items() if applies(k, objective, method)]


def _size(spec: BaseSpec) -> str:
    return "small" if spec.params_b <= 3 else "medium" if spec.params_b <= 15 else "large"


def defaults(objective: str, method: str, spec: BaseSpec, preset: str = "recommended") -> dict:
    size = _size(spec)
    full = method == "full"
    lr = {"sft": 2e-4, "distillation": 2e-4, "pretrain": 1e-4, "vision_sft": 1e-4, "dpo": 5e-6, "rft": 1e-5}[objective]
    if full:
        lr = {"sft": 1e-5, "distillation": 1e-5, "pretrain": 2e-5, "vision_sft": 1e-5, "dpo": 5e-7, "rft": 1e-6}[objective]
    elif objective in ("dpo", "rft"):
        lr *= 10                      # LoRA learns through a low-rank update: a larger step than full weights
    if size == "large":
        lr /= 2
    hp: dict = {
        "epochs": {"pretrain": 1, "dpo": 2, "rft": 1}.get(objective, 3),
        "learning_rate": float(f"{lr:.3g}"),
        "batch_size": {"small": 32, "medium": 16, "large": 16}[size] if objective != "rft" else 16,
        "max_seq_length": 4096 if objective == "pretrain" else 2048,
        "warmup_ratio": 0.1 if objective != "rft" else 0.03,
        "max_steps": 0,
        "checkpoint_every_steps": 100,
    }
    if method in ("lora", "qlora"):
        rank = {"small": 16, "medium": 16, "large": 32}[size]
        hp.update({"lora_rank": rank, "lora_alpha": rank * 2, "lora_dropout": 0.05, "target_modules": ["all"]})
    if objective == "dpo":
        hp.update({"beta": 0.1, "pref_loss": "sigmoid"})
    if objective == "rft":
        hp.update({"num_generations": 8, "kl_coef": 0.04, "max_completion_length": 1024, "temperature": 1.0})
    if objective == "distillation":
        hp.update({"teacher_max_tokens": 1024, "teacher_temperature": 0.6})
    if preset == "quick":
        hp.update({"epochs": 1, "max_steps": 50, "checkpoint_every_steps": 25})
    return hp


def _check(field: str, value) -> str | None:
    f = FIELDS[field]
    t = f["type"]
    if t == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            return "must be a whole number"
    elif t == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "must be a number"
    elif t == "choice":
        return None if value in f["choices"] else f"must be one of {', '.join(f['choices'])}"
    elif t == "modules":
        if not isinstance(value, list) or not value or not all(isinstance(m, str) and m in TARGET_MODULES for m in value):
            return f"must be a non-empty list of {', '.join(TARGET_MODULES)}"
        if "all" in value and len(value) > 1:
            return "`all` cannot be combined with named modules"
        return None
    if t in ("int", "float") and not f["min"] <= value <= f["max"]:
        return f"must be from {f['min']:g} to {f['max']:g}"
    return None


def resolve(objective: str, method: str, spec: BaseSpec, given: dict | None, preset: str = "recommended") -> dict:
    """The preset's values overridden by `given`, after checking each given field. Raises HyperparamError."""
    if objective not in OBJECTIVES or method not in METHODS:
        raise HyperparamError([{"field": "method", "reason": "unknown objective or method"}])
    if preset not in PRESETS:
        raise HyperparamError([{"field": "preset", "reason": f"must be one of {', '.join(PRESETS)}"}])
    errors = []
    given = dict(given or {})
    for k, v in given.items():
        if k not in FIELDS:
            errors.append({"field": k, "reason": "unknown hyperparameter"})
        elif not applies(k, objective, method):
            errors.append({"field": k, "reason": f"not used by {OBJECTIVES[objective]['name']} with {METHODS[method]['name']}"})
        elif (problem := _check(k, v)) is not None:
            errors.append({"field": k, "reason": problem})
    hp = {**defaults(objective, method, spec, preset), **{k: v for k, v in given.items() if k in FIELDS}}
    if not errors:
        if hp["max_seq_length"] > spec.max_seq:
            errors.append({"field": "max_seq_length", "reason": f"{spec.name} supports at most {spec.max_seq} tokens"})
        if "lora_alpha" in hp and hp["lora_alpha"] < hp["lora_rank"] // 4:
            errors.append({"field": "lora_alpha", "reason": "should be at least a quarter of lora_rank"})
        if objective == "rft" and hp["batch_size"] % hp["num_generations"]:
            errors.append({"field": "batch_size", "reason": "must be a multiple of num_generations (GRPO groups)"})
    if errors:
        raise HyperparamError(errors)
    return hp
