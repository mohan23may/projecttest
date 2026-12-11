"""Facts the optimiser reads, each traced to a pinned source (docs/INFERENCE-OPTIMISER.md, "Verified against").

The JSON files in `facts/` were written from the engines' and tools' own source trees at a fixed tag and commit, from
model config.json files, and from arXiv papers (quote and page). Every entry carries a `source` (`path:line` in the
tagged tree, a URL, or a page). Nothing here is fetched at run time; the files are read once.

| File | What |
|---|---|
| vllm.json | vLLM v0.35.0 engine arguments, defaults and choices, quantization and speculative methods, metric names, KV formula |
| vllm_parsers.json | vLLM v0.35.0 tool-call and reasoning parser registries, reasoning efforts, --limit-mm-per-prompt, --scheduling-policy, cache_salt, LoRA admin routes |
| sglang.json | SGLang v1.0.0 server arguments and choices, metric names |
| trtllm.json | TensorRT-LLM v1.3.0 (PyTorch backend) LLM-API arguments, scheduler policies, speculative configs, KV formula |
| quantization.json | llm-compressor 0.15.0 modifiers and compressed-tensors 0.20.1 preset schemes |
| evaluation.json | lm-evaluation-harness v0.4.9 tasks, n-shot rules and the OpenAI-compatible model types |
| gateway.json | Gateway API Inference Extension v1.0.0 / v1.6.2, llm-d inference scheduler v0.3.0 / v1.1.0 plugins, LMCache |
| models.json | the catalogue models' attention shape from each model's config.json |
| papers.json | papers the optimiser cites, with the verified quote and page |
"""
import json
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).resolve().parent / "facts"
FILES = ("vllm", "vllm_parsers", "sglang", "trtllm", "quantization", "evaluation", "gateway", "models", "papers")
ENGINES = {"vllm": "vllm", "sglang": "sglang", "trtllm": "trtllm", "tensorrt-llm": "trtllm"}


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    if name not in FILES:
        raise KeyError(f"no facts file {name!r}")
    return json.loads((DIR / f"{name}.json").read_text())


def sources(name: str) -> list[dict]:
    """The pinned trees a facts file was read from: [{repo, tag, commit, url}]. Engine files carry one at the top."""
    d = load(name)
    if "sources" in d:
        return [{"repo": s["repo"], "tag": s["tag"], "commit": s["commit"], "url": s.get("url")} for s in d["sources"]]
    if "commit" in d:
        return [{"repo": d["engine"], "tag": d["version"], "commit": d["commit"], "url": d.get("source")}]
    return []


def engine_arg(engine: str, name: str) -> dict:
    """One engine argument: flag, type, default, default_rule, choices and source. KeyError if the engine has none."""
    return load(ENGINES[engine])["args"][name]


def engine_version(engine: str) -> dict:
    d = load(ENGINES[engine])
    return {"engine": d["engine"], "version": d["version"], "commit": d["commit"]}


def model_arch(model_id: str) -> dict | None:
    """The attention shape of a catalogue model by its library name, NIM id (`meta/...`) or Hugging Face repository."""
    if not model_id:
        return None
    models = load("models")["models"]
    key = model_id.strip()
    if key in models:
        return {"id": key, **models[key]}
    low = key.lower()
    for k, m in models.items():
        if k.lower() == low or (m.get("hf_repo") or "").lower() == low:
            return {"id": k, **m}
    # A Hugging Face id of a library model whose config was read from a mirror (gated repository).
    from ..inference.catalogue import CATALOGUE_PROVENANCE
    for name, p in CATALOGUE_PROVENANCE.items():
        if p["source_repo"].lower() == low and name in models:
            return {"id": name, **models[name]}
    tail = low.split("/")[-1]
    if tail in models:
        return {"id": tail, **models[tail]}
    return None


def paper(paper_id: str) -> list[dict]:
    """Every verified claim the optimiser may cite from one arXiv paper (id like 2411.02355)."""
    out = [p for p in load("papers")["papers"] if p["id"] == paper_id]
    if not out:
        raise KeyError(f"paper {paper_id} is not in papers.json")
    return out


def paper_title(paper_id: str) -> str:
    return paper(paper_id)[0]["title"]
