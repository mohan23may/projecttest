"""Fine-tuning objectives, tuning methods, base models and which combinations are supported.

An *objective* says what is learned (SFT, DPO, RFT, distillation, continued pre-training, vision-language SFT); a
*method* says which weights change (LoRA, QLoRA, full). Support is decided from a base model's spec (architecture,
size, modality), so an imported model with a known architecture gets the same rules as a catalogue model.
"""
from dataclasses import asdict, dataclass

OBJECTIVES = {
    "sft": {"name": "Supervised fine-tuning", "dataset_format": "chat", "trainer": "llamafactory", "stage": "sft",
            "for": "Teach a format, tone or task from example conversations."},
    "dpo": {"name": "Preference tuning (DPO)", "dataset_format": "preference", "trainer": "llamafactory", "stage": "dpo",
            "for": "Prefer one answer over another, from pairs of chosen and rejected replies."},
    "rft": {"name": "Reinforcement fine-tuning (GRPO)", "dataset_format": "prompts", "trainer": "trl-grpo", "stage": "grpo",
            "for": "Improve on tasks with a checkable answer, scored by graders instead of written examples."},
    "distillation": {"name": "Distillation", "dataset_format": "prompts", "trainer": "llamafactory", "stage": "sft",
                     "for": "A larger teacher model answers your prompts, then a smaller student learns from its answers."},
    "pretrain": {"name": "Continued pre-training", "dataset_format": "text", "trainer": "llamafactory", "stage": "pt",
                 "for": "Absorb a domain's vocabulary and facts from raw text before any instruction tuning."},
    "vision_sft": {"name": "Vision-language fine-tuning", "dataset_format": "multimodal", "trainer": "llamafactory",
                   "stage": "sft", "for": "Teach an image-and-text model from conversations that include images."},
}

METHODS = {
    "lora": {"name": "LoRA", "for": "Small adapter weights on a frozen base. Fast and cheap; hot-loads onto a running base deployment.",
             "result_kind": "lora"},
    "qlora": {"name": "QLoRA", "for": "LoRA on a 4-bit (NF4) base: the least GPU memory. The adapter is merged into the bf16 base.",
              "result_kind": "full"},
    "full": {"name": "Full parameter", "for": "Every weight changes (DeepSpeed ZeRO-3 across GPUs). Most capacity; its own deployment.",
             "result_kind": "full"},
}


@dataclass(frozen=True)
class BaseSpec:
    name: str                 # catalogue name, or the imported model's name
    hf_id: str
    architecture: str         # config.json architectures[0]
    params_b: float           # parameters, billions
    hidden: int
    layers: int
    vocab: int
    modality: str = "text"    # text | vision
    moe: bool = False
    template: str = "default"  # LLaMA-Factory chat template
    max_seq: int = 32768

    def out(self) -> dict:
        return asdict(self)


BASE_MODELS = {s.name: s for s in [
    BaseSpec("llama-3.1-8b-instruct", "meta-llama/Llama-3.1-8B-Instruct", "LlamaForCausalLM", 8.03, 4096, 32, 128256, template="llama3", max_seq=131072),
    BaseSpec("llama-3.3-70b-instruct", "meta-llama/Llama-3.3-70B-Instruct", "LlamaForCausalLM", 70.6, 8192, 80, 128256, template="llama3", max_seq=131072),
    BaseSpec("qwen2.5-0.5b-instruct", "Qwen/Qwen2.5-0.5B-Instruct", "Qwen2ForCausalLM", 0.49, 896, 24, 151936, template="qwen"),
    BaseSpec("qwen2.5-1.5b-instruct", "Qwen/Qwen2.5-1.5B-Instruct", "Qwen2ForCausalLM", 1.54, 1536, 28, 151936, template="qwen"),
    BaseSpec("qwen2.5-7b-instruct", "Qwen/Qwen2.5-7B-Instruct", "Qwen2ForCausalLM", 7.62, 3584, 28, 152064, template="qwen"),
    BaseSpec("mistral-7b-instruct-v0.3", "mistralai/Mistral-7B-Instruct-v0.3", "MistralForCausalLM", 7.25, 4096, 32, 32768, template="mistral"),
    BaseSpec("gpt-oss-20b", "openai/gpt-oss-20b", "GptOssForCausalLM", 20.9, 2880, 24, 201088, moe=True, template="gpt", max_seq=131072),
    BaseSpec("qwen2.5-vl-7b-instruct", "Qwen/Qwen2.5-VL-7B-Instruct", "Qwen2_5_VLForConditionalGeneration", 8.29, 3584, 28, 152064,
             modality="vision", template="qwen2_vl", max_seq=32768),
]}

# Architectures the trainer image is built and tested for. Imported weights must have one of these.
TEXT_ARCHITECTURES = {"LlamaForCausalLM", "Qwen2ForCausalLM", "Qwen3ForCausalLM", "MistralForCausalLM", "GptOssForCausalLM"}
VISION_ARCHITECTURES = {"Qwen2_5_VLForConditionalGeneration"}
SUPPORTED_ARCHITECTURES = TEXT_ARCHITECTURES | VISION_ARCHITECTURES
TEMPLATES = {"LlamaForCausalLM": "llama3", "Qwen2ForCausalLM": "qwen", "Qwen3ForCausalLM": "qwen3", "MistralForCausalLM": "mistral",
             "GptOssForCausalLM": "gpt", "Qwen2_5_VLForConditionalGeneration": "qwen2_vl"}

RFT_FULL_MAX_B = 34        # GRPO generates rollouts while it trains: larger models are LoRA-only
RFT_MAX_B = 72
DISTILL_STUDENT_MAX_B = 15


def by_hf_id(hf_id: str | None) -> BaseSpec | None:
    hf_id = (hf_id or "").removeprefix("hf://")
    return next((s for s in BASE_MODELS.values() if s.hf_id == hf_id), None)


def support(spec: BaseSpec, objective: str, method: str) -> str | None:
    """None when the combination is supported, else the reason it is not."""
    if objective not in OBJECTIVES:
        return f"unknown objective {objective}"
    if method not in METHODS:
        return f"unknown method {method}"
    if spec.architecture not in SUPPORTED_ARCHITECTURES:
        return f"architecture {spec.architecture} is not supported by the trainer"
    vision = spec.modality == "vision"
    if objective == "vision_sft" and not vision:
        return "vision-language fine-tuning needs an image-and-text base model"
    if vision and objective not in ("vision_sft", "sft"):
        return "image-and-text models support SFT and vision-language SFT only"
    if spec.moe and method != "lora":
        return "mixture-of-experts models support LoRA only"
    if spec.moe and objective not in ("sft", "dpo"):
        return "mixture-of-experts models support SFT and DPO only"
    if objective == "rft":
        if method == "qlora":
            return "RFT rollouts need bf16 weights; use LoRA or full"
        if spec.params_b > RFT_MAX_B:
            return f"RFT is offered up to {RFT_MAX_B}B parameters"
        if method == "full" and spec.params_b > RFT_FULL_MAX_B:
            return f"full-parameter RFT is offered up to {RFT_FULL_MAX_B}B parameters; use LoRA"
    if objective == "distillation" and spec.params_b > DISTILL_STUDENT_MAX_B:
        return f"a distillation student has at most {DISTILL_STUDENT_MAX_B}B parameters"
    if objective == "pretrain" and method == "qlora":
        return "continued pre-training uses LoRA or full"
    return None


def matrix(spec: BaseSpec) -> dict:
    """objective -> method -> {"supported", "reason"} for one base model."""
    return {o: {m: {"supported": support(spec, o, m) is None, "reason": support(spec, o, m)} for m in METHODS} for o in OBJECTIVES}


def catalogue() -> dict:
    return {
        "objectives": [{"key": k, **v, "base_models": [s.name for s in BASE_MODELS.values()
                                                       if any(support(s, k, m) is None for m in METHODS)]}
                       for k, v in OBJECTIVES.items()],
        "methods": [{"key": k, **v} for k, v in METHODS.items()],
        "base_models": [{**s.out(), "support": matrix(s)} for s in BASE_MODELS.values()],
    }
