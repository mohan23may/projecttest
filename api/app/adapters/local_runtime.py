"""Local development runtimes: SERVING_ADAPTER=local and GATEWAY_ADAPTER=local.

They behave like the mocks (same bookkeeping, same metering records) with two differences:
- their state is saved under LOCAL_DATA_DIR, so endpoints, routes and keys survive an API restart;
- the gateway answers chats with the real model: the route's base model from Hugging Face plus, for a fine-tuned
  version, its LoRA adapter (transformers + peft, on a GPU if there is one). Token counts come from the tokenizer.

Development only. Production serving is Rafay Token Factory, KServe or vLLM (SPEC.md 16.3); prompts and replies are
not kept.
"""
import json
import random
import threading
import time
from dataclasses import asdict
from pathlib import Path

from .. import config
from .gateway import GatewayError, MockGateway
from .serving import EndpointSpec, MockServing, Route


def _state_file(name: str) -> Path:
    root = Path(config.LOCAL_DATA_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / name


class LocalServing(MockServing):
    def __init__(self) -> None:
        super().__init__()
        self.file = _state_file("serving.json")
        if self.file.exists():
            for ext_id, ep in json.loads(self.file.read_text()).items():
                self.endpoints[ext_id] = {**ep, "spec": EndpointSpec(**ep["spec"]), "routes": [Route(**r) for r in ep["routes"]]}

    def _save(self) -> None:
        out = {k: {**v, "spec": asdict(v["spec"]), "routes": [asdict(r) for r in v["routes"]]} for k, v in self.endpoints.items()}
        self.file.write_text(json.dumps(out, indent=1))

    def create_endpoint(self, spec):
        ext = super().create_endpoint(spec)
        self._save()
        return ext

    def set_routes(self, external_id, routes):
        super().set_routes(external_id, routes)
        self._save()

    def delete(self, external_id):
        super().delete(external_id)
        self._save()


class _Models:
    """Loaded models, newest kept; at most two at a time so a laptop does not run out of memory."""

    def __init__(self) -> None:
        self.cache: dict[tuple, tuple] = {}
        self.lock = threading.Lock()

    def get(self, base: str, adapter: str | None):
        key = (base, adapter)
        with self.lock:
            if key in self.cache:
                self.cache[key] = self.cache.pop(key)
                return self.cache[key]
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
            device = config.LOCAL_DEVICE
            if device == "auto":
                device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
            dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float32
            tok = AutoTokenizer.from_pretrained(adapter or base)
            model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=dtype)
            if adapter:
                from peft import PeftModel
                model = PeftModel.from_pretrained(model, adapter)
            model = model.to(device).eval()
            while len(self.cache) >= 2:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (tok, model, device)
            return self.cache[key]


def resolve(route: Route) -> tuple[str, str | None]:
    """(base model to load, adapter folder or None) for a route."""
    uri = route.artifact_uri
    if route.kind == "lora":
        if not uri.startswith("file://"):
            raise GatewayError(409, "artifact_not_local", f"The adapter is at {uri}; the local gateway can only load local files")
        from urllib.parse import unquote, urlparse
        path = unquote(urlparse(uri).path)
        if len(path) > 2 and path[0] == "/" and path[2] == ":":      # file:///C:/... on Windows
            path = path[1:]
        return (route.base_model or "").removeprefix("hf://"), path
    return uri.removeprefix("hf://"), None


class LocalGateway(MockGateway):
    def __init__(self, serving: MockServing | None = None) -> None:
        super().__init__()
        self.serving = serving
        self.models = _Models()
        self.file = _state_file("gateway.json")
        if self.file.exists():
            state = json.loads(self.file.read_text())
            self.keys, self.published = state.get("keys", {}), state.get("published", {})
            self.requests = state.get("requests", [])          # token counts only, for metering after a restart

    def _save(self) -> None:
        self.requests = self.requests[-50_000:]
        self.file.write_text(json.dumps({"keys": self.keys, "published": self.published, "requests": self.requests}))

    def create_key(self, *a, **k):
        out = super().create_key(*a, **k)
        self._save()
        return out

    def revoke_key(self, external_id):
        super().revoke_key(external_id)
        self._save()

    def publish_endpoint(self, *a, **k):
        super().publish_endpoint(*a, **k)
        self._save()

    def unpublish_endpoint(self, endpoint_id):
        super().unpublish_endpoint(endpoint_id)
        self._save()

    def _routes(self, endpoint_id: str) -> list[Route]:
        from .serving import get_serving
        serving = self.serving or get_serving()
        for ep in serving.endpoints.values():
            if ep["spec"].endpoint_id == endpoint_id and not ep["deleted"]:
                return ep["routes"]
        return []

    def chat(self, model_name, messages, params):
        if model_name not in self.published:
            raise GatewayError(404, "model_not_found", f"No published endpoint for {model_name}")
        target = self.published[model_name]
        routes = self._routes(target["endpoint_id"])
        if not routes:
            raise GatewayError(409, "nothing_deployed", "Deploy a model version to this endpoint first")
        route = random.choices(routes, weights=[r.traffic_percent for r in routes])[0]   # canary split, as the gateway does
        base, adapter = resolve(route)
        try:
            tok, model, device = self.models.get(base, adapter)
        except Exception as e:
            raise GatewayError(502, "model_load_failed", f"Could not load {base}{' + adapter' if adapter else ''}: {e}") from e
        import torch
        prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        ids = tok(prompt, return_tensors="pt").to(device)
        temperature = float(params.get("temperature") or 0.0)
        t0 = time.monotonic()
        with torch.no_grad():
            gen = model.generate(**ids, max_new_tokens=int(params.get("max_tokens") or 256), do_sample=temperature > 0,
                                 temperature=temperature if temperature > 0 else None, top_p=0.9 if temperature > 0 else None,
                                 pad_token_id=tok.pad_token_id or tok.eos_token_id)
        out_ids = gen[0, ids["input_ids"].shape[1]:]
        reply = tok.decode(out_ids, skip_special_tokens=True).strip()
        n_in, n_out = int(ids["input_ids"].shape[1]), int(out_ids.shape[0])
        self.requests.append({"ts": self.clock(), "endpoint_id": target["endpoint_id"], "organisation_id": target["organisation_id"],
                              "project_id": target["project_id"], "input_tokens": n_in, "cache_read_input_tokens": 0,
                              "output_tokens": n_out})
        self._save()
        return {"id": "chatcmpl-local", "object": "chat.completion", "model": model_name,
                "served_by": {"base_model": base, "adapter": bool(adapter), "model_version_id": route.model_version_id,
                              "device": device, "seconds": round(time.monotonic() - t0, 2)},
                "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": n_in, "completion_tokens": n_out, "total_tokens": n_in + n_out}}
