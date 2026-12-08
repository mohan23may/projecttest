"""NVIDIA NIM catalogue (docs/REDESIGN.md section 4).

`MockNimCatalogue` serves a checked-in snapshot of real NIM container images (`nvcr.io/nim/<publisher>/<model>`), taken
from NVIDIA's public repositories and documentation in December 2026. Image paths, tasks and tags are real; parameter
counts are the models' published sizes. GPU profiles are not copied from NVIDIA's support matrices: the planner works
them out from the parameter count and precision, and a real deployment confirms them with `list-model-profiles` or the
NIM Metadata API.

`NgcNimCatalogue` (NIM_CATALOGUE_ADAPTER=ngc) adds each image's published profiles from the public NIM Metadata API,
`GET https://api.ngc.nvidia.com/v2/nim/metadata?resourceId=nim/<publisher>/<model>&tag=<tag>`. NGC has no documented
public search endpoint, so the list of images stays the snapshot's.
"""
import json
import os
import urllib.parse
import urllib.request

# id, publisher, model, task, tag, params (billions, total), active params (MoE) or None, context, licence, description
_RAW = [
    ("meta/llama-3.1-8b-instruct", "meta", "llama-3.1-8b-instruct", "chat", "2.0.12", 8, None, 131072,
     "NVIDIA Open Model Agreement / Llama 3.1 Community License", "Fast general chat and tool calling; the usual first model."),
    ("meta/llama-3.3-70b-instruct", "meta", "llama-3.3-70b-instruct", "chat", "2.1.6", 70, None, 131072,
     "NVIDIA Open Model Agreement / Llama 3.3 Community License", "High-quality chat, reasoning and multilingual answers."),
    ("openai/gpt-oss-120b", "openai", "gpt-oss-120b", "reasoning", "2.1.7", 117, 5.1, 131072, "Apache-2.0",
     "Open-weight reasoning model (mixture of experts) with adjustable reasoning effort."),
    ("openai/gpt-oss-20b", "openai", "gpt-oss-20b", "reasoning", "latest", 21, 3.6, 131072, "Apache-2.0",
     "Smaller open-weight reasoning model; fits one GPU."),
    ("nvidia/nemotron-3-super-120b-a12b", "nvidia", "nemotron-3-super-120b-a12b", "reasoning", "2.0.9", 120, 12, 262144,
     "NVIDIA Open Model License", "Hybrid mixture-of-experts reasoning model for agents and RAG."),
    ("nvidia/nemotron-nano-12b-v2-vl", "nvidia", "nemotron-nano-12b-v2-vl", "vision", "latest", 12, None, 131072,
     "NVIDIA Open Model License", "Vision-language model: documents, charts, images and video frames."),
    ("nvidia/llama-nemotron-embed-1b-v2", "nvidia", "llama-nemotron-embed-1b-v2", "embedding", "1.13.0", 1, None, 8192,
     "NVIDIA Open Model License", "Multilingual text embeddings for retrieval."),
    ("nvidia/llama-nemotron-embed-vl-1b-v2", "nvidia", "llama-nemotron-embed-vl-1b-v2", "embedding", "1.12.0", 1, None, 8192,
     "NVIDIA Open Model License", "Embeddings for text and page images (multimodal retrieval)."),
    ("nvidia/llama-nemotron-rerank-1b-v2", "nvidia", "llama-nemotron-rerank-1b-v2", "reranking", "1.10.0", 1, None, 8192,
     "NVIDIA Open Model License", "Reranks retrieved passages by relevance to the question."),
    ("nvidia/nemotron-page-elements-v3", "nvidia", "nemotron-page-elements-v3", "document", "latest", 0.1, None, 0,
     "NVIDIA Open Model License", "Finds tables, charts and titles on document pages."),
    ("nvidia/nemotron-table-structure-v1", "nvidia", "nemotron-table-structure-v1", "document", "latest", 0.1, None, 0,
     "NVIDIA Open Model License", "Reads the rows and columns of tables in documents."),
    ("nvidia/nemotron-ocr-v1", "nvidia", "nemotron-ocr-v1", "document", "latest", 0.1, None, 0,
     "NVIDIA Open Model License", "Optical character recognition for scanned pages."),
    ("nvidia/nemotron-parse", "nvidia", "nemotron-parse", "document", "latest", 1, None, 0,
     "NVIDIA Open Model License", "Turns PDFs and scans into structured text."),
    ("nvidia/llama-3.1-nemoguard-8b-content-safety", "nvidia", "llama-3.1-nemoguard-8b-content-safety", "safety", "latest", 8, None, 8192,
     "NVIDIA Community Models License", "Content-safety classifier for gateway input and output rails."),
    ("nvidia/llama-3.1-nemotron-safety-guard-8b-v3", "nvidia", "llama-3.1-nemotron-safety-guard-8b-v3", "safety", "1.14.0", 8, None, 8192,
     "NVIDIA Community Models License", "Multilingual safety classifier with 23 categories."),
    ("nvidia/llama-3.1-nemoguard-8b-topic-control", "nvidia", "llama-3.1-nemoguard-8b-topic-control", "safety", "1.10.1", 8, None, 8192,
     "NVIDIA Community Models License", "Keeps conversations on the topics you allow."),
    ("nvidia/nemoguard-jailbreak-detect", "nvidia", "nemoguard-jailbreak-detect", "safety", "1.10.1", 0.1, None, 0,
     "NVIDIA Community Models License", "Detects attempts to override a model's instructions."),
    ("nvidia/gliner-pii", "nvidia", "gliner-pii", "safety", "latest", 0.5, None, 0,
     "NVIDIA Open Model License", "Finds and masks personal data (names, emails, card numbers) in text."),
    ("nvidia/parakeet-1-1b-rnnt-multilingual", "nvidia", "parakeet-1-1b-rnnt-multilingual", "speech", "latest", 1.1, None, 0,
     "NVIDIA AI Enterprise", "Multilingual speech recognition (HTTP 9000, gRPC 50051)."),
    ("nvidia/magpie-tts-multilingual", "nvidia", "magpie-tts-multilingual", "speech", "latest", 0.4, None, 0,
     "NVIDIA AI Enterprise", "Multilingual text to speech."),
]
NATIVE_PRECISION = {"gpt-oss-120b": "mxfp4", "gpt-oss-20b": "mxfp4"}   # weights published in MXFP4
TASKS = ["chat", "reasoning", "vision", "embedding", "reranking", "document", "safety", "speech"]
LLM_TASKS = {"chat", "reasoning", "vision"}


def _item(row) -> dict:
    nid, pub, model, task, tag, params, active, ctx, lic, desc = row
    from .planner import gpu_options, tiers_for
    item = {"id": nid, "publisher": pub, "name": model, "task": task, "image": f"nvcr.io/nim/{pub}/{model}:{tag}",
            "tag": tag, "params_b": params, "active_params_b": active, "context_length": ctx or None, "licence": lic,
            "description": desc, "engine": "nim", "profiles_source": "estimated"}
    item["native_precision"] = NATIVE_PRECISION.get(model)
    item["gpus"] = gpu_options(params, task, item["native_precision"])
    item["tiers"] = tiers_for(model, task)
    return item


class MockNimCatalogue:
    def items(self) -> list[dict]:
        return [_item(r) for r in _RAW]

    def get(self, nim_id: str) -> dict | None:
        return next((i for i in self.items() if i["id"] == nim_id), None)


class NgcNimCatalogue(MockNimCatalogue):
    """Adds the published profiles from NVIDIA's public NIM Metadata API to each snapshot entry."""
    BASE = "https://api.ngc.nvidia.com/v2/nim/metadata"

    def __init__(self, fetch=None) -> None:
        self.fetch = fetch or (lambda url: json.load(urllib.request.urlopen(url, timeout=10)))
        self.cache: dict[str, list] = {}

    def profiles(self, item: dict) -> list:
        key = f"nim/{item['publisher']}/{item['name']}"
        if key not in self.cache:
            url = f"{self.BASE}?{urllib.parse.urlencode({'resourceId': key, 'tag': item['tag']})}"
            try:
                body = self.fetch(url)
                self.cache[key] = body if isinstance(body, list) else body.get("profiles", [])
            except Exception:                      # the snapshot's estimate stays when NGC cannot be reached
                self.cache[key] = []
        return self.cache[key]

    def items(self) -> list[dict]:
        out = []
        for item in super().items():
            published = self.profiles(item)
            if published:
                item["published_profiles"] = [{"profile_id": p.get("profile_id"), "tested_gpu_devices": p.get("tested_gpu_devices"),
                                               "precision": p.get("precision"), "tp": p.get("tp")} for p in published]
                item["profiles_source"] = "ngc"
            out.append(item)
        return out


_instance = None


def get_nim_catalogue():
    global _instance
    if _instance is None:
        _instance = NgcNimCatalogue() if os.getenv("NIM_CATALOGUE_ADAPTER", "mock") == "ngc" else MockNimCatalogue()
    return _instance


def reset() -> None:
    global _instance
    _instance = None
