"""Quantisation recipes (llm-compressor 0.15.0 + compressed-tensors 0.20.1) and the lm-eval quality gate that follows.

Scheme names are compressed-tensors preset names (quantization.json preset_schemes, looked up upper-cased); modifier
arguments are shown with their source defaults so the recipe says exactly what runs:
- GPTQModifier: block_size 128, dampening_frac 0.01, actorder "static" (src/llmcompressor/modifiers/gptq/base.py:130-132);
- AWQModifier is a transform in 0.15.0 and must be followed by QuantizationModifier or GPTQModifier, which carries the
  scheme (src/llmcompressor/modifiers/transform/awq/base.py:72-75);
- SmoothQuantModifier: smoothing_strength 0.5 by default (transform/smoothquant/base.py:107). The SmoothQuant paper
  (2211.10438 p5) calls 0.5 the sweet spot for OPT and BLOOM only; GLM-130B used 0.75 and Llama-2/Mistral/Mixtral/Falcon
  0.6-0.9 by grid search (p7); llm-compressor's own INT8 example uses 0.8;
- oneshot: num_calibration_samples 512 (src/llmcompressor/entrypoints/oneshot.py:397).

The onboarding pipeline (app/products/inference/onboarding.py) uses these for its fp8 / int8 / int4 choices; its tool
adapter is still a mock (the real jobs need GPUs: NotBuilt).
"""
from . import facts

LLM_COMPRESSOR = "0.15.0"
COMPRESSED_TENSORS = "0.20.1"
EXAMPLES_BASE = f"https://github.com/vllm-project/llm-compressor/tree/{LLM_COMPRESSOR}/"

# Optimiser precision -> recipe. `scheme` is the compressed-tensors preset; `calibration` whether data is needed.
RECIPES = {
    "fp8": {"scheme": "FP8_DYNAMIC", "label": "FP8 W8A8 (dynamic per-token activations)", "calibration": False,
            "example": "FP8_DYNAMIC / FP8_BLOCK"},
    "w8a8_int8": {"scheme": "W8A8", "label": "INT8 W8A8 (SmoothQuant + GPTQ)", "calibration": True,
                  "example": "W8A8 INT8 (SmoothQuant + GPTQ)"},
    "w4a16": {"scheme": "W4A16", "label": "INT4 weights, 16-bit activations (GPTQ, group 128)", "calibration": True,
              "example": "W4A16 (GPTQ)"},
    "w4a16_awq": {"scheme": "W4A16_ASYM", "label": "INT4 weights, asymmetric (AWQ transform + QuantizationModifier)",
                  "calibration": True, "example": "AWQ (W4A16_ASYM, also FP8_DYNAMIC/FP8_BLOCK/W4AFP8)"},
    "nvfp4": {"scheme": "NVFP4", "label": "NVFP4 weights and activations (Blackwell)", "calibration": True,
              "example": "NVFP4 (W4A4 FP4)"},
}
# The onboarding pipeline's choices (POST /v1/inference/onboarding quantisation) -> recipe.
ONBOARDING = {"fp8": "fp8", "int8": "w8a8_int8", "int4": "w4a16"}

# perf/lm_eval/tasks.yaml, the platform's quality gate (test_eval_plan_matches_perf_tasks keeps them equal).
LM_EVAL_VERSION = "0.4.9"
GATE_TASKS = [
    {"name": "mmlu", "metric": "acc,none", "tolerance": 0.010, "endpoint": "completions", "num_fewshot": 5, "output_type": "multiple_choice"},
    {"name": "arc_challenge", "metric": "acc_norm,none", "tolerance": 0.015, "endpoint": "completions", "num_fewshot": 25, "output_type": "multiple_choice"},
    {"name": "hellaswag", "metric": "acc_norm,none", "tolerance": 0.010, "endpoint": "completions", "num_fewshot": 10, "output_type": "multiple_choice"},
    {"name": "truthfulqa_mc2", "metric": "acc,none", "tolerance": 0.015, "endpoint": "completions", "num_fewshot": 0, "output_type": "multiple_choice"},
    {"name": "gsm8k", "metric": "exact_match,strict-match", "tolerance": 0.020, "endpoint": "completions", "num_fewshot": 5, "output_type": "generate_until"},
    {"name": "ifeval", "metric": "prompt_level_strict_acc,none", "tolerance": 0.020, "endpoint": "chat", "num_fewshot": 0, "output_type": "generate_until"},
]
MAX_DIVERGENCE = 0.05


def _q() -> dict:
    return facts.load("quantization")


def _default(modifier: str, arg: str):
    return _q()["modifiers"][modifier]["args"][arg]["default"]


def _gptq_args() -> str:
    actorder = str(_default("GPTQModifier", "actorder")).split(" ")[0]        # "static (Sentinel; ...)" -> static
    return (f'block_size={_default("GPTQModifier", "block_size")}, dampening_frac={_default("GPTQModifier", "dampening_frac")}, '
            f'actorder="{actorder}"')


def recipe(precision: str, model_id: str = "<model>", kv_fp8: bool = False) -> dict:
    """The llm-compressor recipe for a precision, as Python, with what each value rests on."""
    if precision not in RECIPES:
        return {"precision": precision, "recipe": None, "reason": "No quantisation: the model is served at "
                f"{precision.upper()} as shipped."}
    r = RECIPES[precision]
    scheme = r["scheme"]
    presets = _q()["preset_schemes"]["all_names"]["value"]
    assert scheme in presets, scheme
    samples = _q()["oneshot"]["args"]["num_calibration_samples"]["default"]
    kv = ""
    if kv_fp8:
        kv = (',\n        kv_cache_scheme={"num_bits": 8, "type": "float", "strategy": "tensor", "dynamic": False, '
              '"symmetric": True}')
    imports = ["from llmcompressor import oneshot"]
    if precision == "fp8":
        imports.append("from llmcompressor.modifiers.quantization import QuantizationModifier")
        body = f'recipe = [\n    QuantizationModifier(targets="Linear", scheme="{scheme}", ignore=["lm_head"]{kv}),\n]'
    elif precision == "w8a8_int8":
        imports += ["from llmcompressor.modifiers.gptq import GPTQModifier",
                    "from llmcompressor.modifiers.transform.smoothquant import SmoothQuantModifier"]
        body = (f'recipe = [\n    SmoothQuantModifier(smoothing_strength={_default("SmoothQuantModifier", "smoothing_strength")}),\n'
                f'    GPTQModifier(targets="Linear", scheme="{scheme}", ignore=["lm_head"], {_gptq_args()}{kv}),\n]')
    elif precision == "w4a16":
        imports.append("from llmcompressor.modifiers.gptq import GPTQModifier")
        body = f'recipe = [\n    GPTQModifier(targets="Linear", scheme="{scheme}", ignore=["lm_head"], {_gptq_args()}{kv}),\n]'
    elif precision == "w4a16_awq":
        imports += ["from llmcompressor.modifiers.quantization import QuantizationModifier",
                    "from llmcompressor.modifiers.transform.awq import AWQModifier"]
        body = (f'recipe = [\n    AWQModifier(duo_scaling={_default("AWQModifier", "duo_scaling")}, n_grid={_default("AWQModifier", "n_grid")}),\n'
                f'    QuantizationModifier(targets="Linear", scheme="{scheme}", ignore=["lm_head"]{kv}),\n]')
    else:   # nvfp4
        imports.append("from llmcompressor.modifiers.quantization import QuantizationModifier")
        body = f'recipe = [\n    QuantizationModifier(targets="Linear", scheme="{scheme}", ignore=["lm_head"]{kv}),\n]'
    needs_data = r["calibration"] or kv_fp8
    call = (f'oneshot(model=MODEL_ID, recipe=recipe, dataset=CALIBRATION_DATASET, num_calibration_samples={samples},\n'
            f'        output_dir=OUTPUT_DIR)' if needs_data else 'oneshot(model=MODEL_ID, recipe=recipe, output_dir=OUTPUT_DIR)')
    text = "\n".join([*imports, "", f'MODEL_ID = "{model_id}"', 'OUTPUT_DIR = "<model-store>/<model>-' + scheme.lower() + '"']
                     + (['CALIBRATION_DATASET = "<public calibration set, e.g. the examples\' perfectblend>"'] if needs_data else [])
                     + ["", body, call, ""])
    ex = _q()["examples"][r["example"]]
    notes = []
    if precision == "w8a8_int8":
        notes.append("smoothing_strength 0.5 is llm-compressor's default; SmoothQuant (2211.10438 p5) found 0.5 best for "
                     "OPT and BLOOM only, 0.6-0.9 for Llama-2/Mistral/Mixtral/Falcon (p7), and llm-compressor's INT8 "
                     "example uses 0.8: sweep it and keep the value that passes the gate.")
    if precision == "w4a16_awq":
        notes.append("AWQModifier is a transform in 0.15.0: it only rescales channels and must be paired with "
                     "QuantizationModifier or GPTQModifier, which carries scheme, targets and ignore.")
    if not r["calibration"]:
        notes.append("FP8_DYNAMIC quantises activations per token at run time: no calibration data.")
    if kv_fp8:
        notes.append("kv_cache_scheme calibrates k/v scales from data; serve with --kv-cache-dtype fp8 to use them.")
    notes.append("vLLM reads the compressed-tensors checkpoint's quantization_config itself: deploy it without "
                 "--quantization.")
    return {"precision": precision, "scheme": scheme, "label": r["label"], "tool": f"llm-compressor {LLM_COMPRESSOR}",
            "compressed_tensors": COMPRESSED_TENSORS, "calibration_data": needs_data, "recipe": text,
            "example": {"path": ex["path"], "url": EXAMPLES_BASE + ex["path"], "source": ex["source"]},
            "defaults": {"num_calibration_samples": samples,
                         **({"block_size": _default("GPTQModifier", "block_size"),
                             "dampening_frac": _default("GPTQModifier", "dampening_frac"), "actorder": "static"}
                            if precision in ("w8a8_int8", "w4a16") else {})},
            "basis": {"kind": "engine-source", "ref": "quantization.json modifiers / preset_schemes / oneshot", "note": ""},
            "notes": notes}


def eval_plan(endpoint: str = "https://<endpoint>", model: str = "<served-model-name>",
              tokenizer: str = "<hugging-face-tokenizer>") -> dict:
    """The lm-eval gate (perf/lm_eval/tasks.yaml) against an OpenAI-compatible endpoint: baseline first, then the
    quantised candidate, then perf/lm_eval/compare.py. Scores only: no prompt or output is stored."""
    ev = facts.load("evaluation")
    tasks = []
    for t in GATE_TASKS:
        chat = t["endpoint"] == "chat"
        url = f"{endpoint.rstrip('/')}/v1/{'chat/completions' if chat else 'completions'}"
        args = f"model={model},base_url={url}" + ("" if chat else f",tokenizer={tokenizer}")
        tasks.append({**t, "model_type": "local-chat-completions" if chat else "local-completions", "base_url": url,
                      "command": f"lm_eval --model {'local-chat-completions' if chat else 'local-completions'} "
                                 f"--model_args {args} --tasks {t['name']} --num_fewshot {t['num_fewshot']}"
                                 + (" --apply_chat_template" if chat else "") + " --output_path <dir> --log_samples"})
    return {"tool": f"lm-evaluation-harness {LM_EVAL_VERSION}", "tasks": tasks, "max_divergence": MAX_DIVERGENCE,
            "divergence_applies_to": [t["name"] for t in GATE_TASKS if t["output_type"] == "generate_until"],
            "run": "perf/lm_eval/run.sh <dir> (baseline, then candidate); perf/lm_eval/compare.py <baseline> <candidate>",
            "notes": [
                "base_url is the full URL including /v1/completions or /v1/chat/completions: lm-eval posts to it as given "
                f"({ev['openai_compatible_endpoint']['models']['local-completions']['source']}).",
                "local-chat-completions cannot run log-likelihood (multiple-choice) tasks; those use local-completions "
                f"({ev['openai_compatible_endpoint']['models']['local-chat-completions']['source']}).",
                "truthfulqa_mc2 fixes num_fewshot 0 in its own YAML, so a --num_fewshot is ignored for it "
                f"({ev['num_fewshot_rules']['override']['source']}).",
                "Output divergence is checked on generate_until tasks only: multiple-choice samples log per-choice "
                f"log-likelihood floats ({ev['openai_compatible_endpoint']['samples_contents']['source']}).",
                "The run stores scores only; --log_samples files stay on the runner and hold public benchmark documents."]}
