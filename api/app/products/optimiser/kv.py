"""KV-cache bytes per token, exactly as the pinned engines compute them (facts vllm.json / trtllm.json kv_bytes_formula).

vLLM v0.35.0 (vllm/v1/kv_cache_interface.py:494-516,243-249,526-540; vllm/config/model.py:1919-1929):
- per layer and token, on one tensor-parallel rank: kv_heads_per_rank x (head_size + head_size_v) x dtype bytes, with
  head_size_v = head_size (K and V), and kv_heads_per_rank = max(1, kv_heads // tp): when TP is larger than the number
  of KV heads, the heads are replicated, so each rank still holds one;
- MLA: one latent "head" of (kv_lora_rank + qk_rope_head_dim) with no separate V, not divided by TP;
- sliding-window layers keep at most the window: a request holds the last sliding_window - 1 tokens plus the tokens in
  flight, never more than max_model_len (vllm/v1/core/single_type_kv_cache_manager.py:1106-1135); at steady decode
  that is the window;
- hybrid Mamba models: only the attention layers hold a KV cache; the Mamba state is a fixed size per sequence and is
  not counted here (flagged);
- encoder-only (embedding, reranking) models hold no KV cache.

TensorRT-LLM v1.3.0 (tensorrt_llm/_torch/pyexecutor/resource_manager.py:1562-1610) is the same for BF16 and FP8, and
defines NVFP4 KV as ceil(elems/2) + ceil(elems/16) bytes (one FP8 scale per 16 values). vLLM lists nvfp4 KV dtypes but
the facts do not record their byte layout, so this module refuses them for vLLM rather than guess.

Bytes here are per tensor-parallel rank unless a function says otherwise.
"""
import math
import re

DTYPE_BYTES = {"bf16": 2, "bfloat16": 2, "fp16": 2, "float16": 2, "auto": 2,          # auto: the model's dtype (BF16)
               "fp8": 1, "fp8_e4m3": 1, "fp8_e5m2": 1}
ENGINES = ("vllm", "trtllm")


def known(arch: dict) -> bool:
    """Whether the model's attention shape was recorded (models.json: no config.json for some speech models)."""
    return encoder_only(arch) or arch.get("layers") is not None and arch.get("head_dim") is not None


def encoder_only(arch: dict) -> bool:
    return bool(arch.get("encoder_only")) or arch.get("kv_bytes_per_token_bf16") == 0


def is_mla(arch: dict) -> bool:
    return arch.get("kv_lora_rank") is not None and arch.get("qk_rope_head_dim") is not None


def is_hybrid(arch: dict) -> bool:
    return bool(arch.get("mamba"))


def sliding_layers(arch: dict) -> int:
    """Number of sliding-window attention layers (models.json layer_types_summary, from config.json layer_types)."""
    if not arch.get("sliding_window"):
        return 0
    m = re.search(r"(\d+)\s+sliding_attention", arch.get("layer_types_summary") or "")
    return int(m.group(1)) if m else 0


def kv_heads_per_rank(arch: dict, tp: int, engine: str = "vllm") -> int:
    if is_mla(arch):
        return 1
    if engine == "trtllm":
        return arch["kv_heads"] // tp                       # resource_manager.py: head_dim * num_kv_heads // tp_size
    return max(1, arch["kv_heads"] // tp)                   # vllm/config/model.py:1919-1929 (replicated when tp > kv heads)


def _check(dtype: str, engine: str) -> None:
    if engine not in ENGINES:
        raise ValueError(f"engine {engine!r}: KV bytes are modelled for {', '.join(ENGINES)}")
    if dtype == "nvfp4" and engine != "trtllm":
        raise ValueError("NVFP4 KV cache bytes are modelled for TensorRT-LLM only (trtllm.json kv_bytes_formula)")
    if dtype != "nvfp4" and dtype not in DTYPE_BYTES:
        raise ValueError(f"KV cache dtype {dtype!r} is not modelled")


def _bytes(elems: int, dtype: str) -> int:
    if dtype == "nvfp4":
        return math.ceil(elems / 2) + math.ceil(elems / 16)
    return elems * DTYPE_BYTES[dtype]


def per_layer_bytes(arch: dict, tp: int = 1, dtype: str = "bf16", engine: str = "vllm") -> int:
    """KV bytes one token costs in one attention layer on one tensor-parallel rank."""
    _check(dtype, engine)
    if encoder_only(arch):
        return 0
    if not known(arch):
        raise ValueError(f"{arch.get('id', 'model')}: attention shape not recorded (models.json), so its KV cost is unknown")
    if is_mla(arch):
        return _bytes(arch["kv_lora_rank"] + arch["qk_rope_head_dim"], dtype)
    return _bytes(kv_heads_per_rank(arch, tp, engine) * 2 * arch["head_dim"], dtype)


def layers(arch: dict, pp: int = 1) -> tuple[int, int]:
    """(full-attention layers, sliding-window layers) on one pipeline stage. models.json `layers` counts attention
    layers only (for hybrid models the Mamba layers are left out)."""
    if encoder_only(arch):
        return 0, 0
    if not known(arch):
        raise ValueError(f"{arch.get('id', 'model')}: attention shape not recorded (models.json), so its KV cost is unknown")
    total, sliding = arch["layers"], sliding_layers(arch)
    return math.ceil((total - sliding) / pp), math.ceil(sliding / pp)


def kv_bytes_per_token(arch: dict, tp: int = 1, dtype: str = "bf16", engine: str = "vllm", pp: int = 1) -> int:
    """Every attention layer, uncapped: the figure models.json records as kv_bytes_per_token_bf16 (at tp 1, bf16)."""
    full, sliding = layers(arch, pp)
    return (full + sliding) * per_layer_bytes(arch, tp, dtype, engine)


def marginal_bytes_per_token(arch: dict, tp: int = 1, dtype: str = "bf16", engine: str = "vllm", pp: int = 1) -> int:
    """What one more token of context costs once past the sliding window: the full-attention layers only."""
    full, _ = layers(arch, pp)
    return full * per_layer_bytes(arch, tp, dtype, engine)


def kv_bytes_for_sequence(arch: dict, tokens: int, tp: int = 1, dtype: str = "bf16", engine: str = "vllm", pp: int = 1) -> int:
    """KV bytes one sequence of `tokens` holds on one rank, sliding-window layers capped at the window."""
    full, sliding = layers(arch, pp)
    per = per_layer_bytes(arch, tp, dtype, engine)
    window = arch.get("sliding_window") or 0
    return full * per * tokens + sliding * per * min(tokens, window)


def describe(arch: dict, tp: int = 1, dtype: str = "bf16", engine: str = "vllm") -> dict:
    """The model's attention shape and its KV cost, with the caveats that apply."""
    notes = []
    if encoder_only(arch):
        notes.append("Encoder-only model: no KV cache.")
    elif is_mla(arch):
        notes.append("MLA: one latent of kv_lora_rank + qk_rope_head_dim per layer, not divided by tensor parallelism.")
    elif tp > arch["kv_heads"] and engine == "vllm":
        notes.append(f"Tensor parallel {tp} is more than the model's {arch['kv_heads']} KV heads: vLLM replicates them, "
                     "so each rank holds one head and the KV cost per GPU does not fall further.")
    if sliding_layers(arch):
        notes.append(f"{sliding_layers(arch)} of {arch['layers']} layers use a {arch['sliding_window']}-token sliding window; "
                     "their cache is capped at the window (plus the tokens in flight during prefill).")
    if is_hybrid(arch):
        notes.append(f"Hybrid Mamba model: only the {arch['layers']} attention layers hold a KV cache; each sequence also "
                     "holds a fixed-size Mamba state that is not counted here.")
    return {"attention": arch.get("attention"), "layers": arch.get("layers"), "kv_heads": arch.get("kv_heads"),
            "head_dim": arch.get("head_dim"), "sliding_window": arch.get("sliding_window") if sliding_layers(arch) else None,
            "encoder_only": encoder_only(arch), "hybrid_mamba": is_hybrid(arch), "kv_cache_dtype": dtype,
            "kv_bytes_per_token": None if encoder_only(arch) else kv_bytes_per_token(arch, tp, dtype, engine),
            "kv_bytes_per_token_past_window": None if encoder_only(arch) else marginal_bytes_per_token(arch, tp, dtype, engine),
            "per": "tensor-parallel rank", "notes": notes}
