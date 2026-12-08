"""Bring-your-own weights: checks a model or LoRA adapter before it is registered.

1. File types: weights must be safetensors. Pickle-based formats (.bin, .pt, .pth, .pkl, .ckpt, ...) are refused
   by name and, whatever the name, by content (pickle protocol bytes or a PyTorch zip archive): loading a pickle runs
   code. Only known side files (JSON configs, tokenizer files, text) are allowed next to them.
2. SHA-256 per file: every file is hashed and compared with the pin given in the request and, for Hugging Face, with
   the Hub's LFS hash. A mismatch refuses the import.
3. safetensors header: an 8-byte little-endian length, a JSON header and tensor offsets that fit the file and match
   each tensor's dtype and shape. The parameter count is the sum of the tensors' elements.
4. Architecture: config.json `architectures[0]` must be one the trainer and serving support
   (methods.SUPPORTED_ARCHITECTURES). An adapter's adapter_config.json must be a PEFT LoRA whose base model is a
   catalogue base and whose rank fits the serving engine's --max-lora-rank.
5. Licence: required on every import (recorded as the model's provenance).
"""
import hashlib
import json
import math
import struct

from .methods import SUPPORTED_ARCHITECTURES, TEMPLATES, BaseSpec, by_hf_id

PICKLE_EXTENSIONS = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt", ".joblib", ".npy", ".npz", ".h5", ".msgpack")
SIDE_FILES = (".json", ".txt", ".model", ".md", ".jinja", ".tiktoken", ".py.txt")
SIDE_NAMES = ("LICENSE", "LICENSE.txt", "NOTICE", ".gitattributes", "README.md")
DTYPE_BYTES = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1, "BOOL": 1,
               "F8_E4M3": 1, "F8_E5M2": 1, "U16": 2, "U32": 4, "U64": 8, "F4": 1, "F6_E2M3": 1, "F6_E3M2": 1, "E8M0": 1}
MAX_HEADER = 100 * 1024 * 1024


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def looks_like_pickle(data: bytes) -> bool:
    return (len(data) >= 2 and data[0] == 0x80 and 2 <= data[1] <= 5) or data[:4] == b"PK\x03\x04"


def safetensors_header(data: bytes) -> tuple[dict | None, str | None, int]:
    """(header, problem, parameter count)."""
    if len(data) < 8:
        return None, "shorter than the 8-byte header length", 0
    (n,) = struct.unpack("<Q", data[:8])
    if n > MAX_HEADER or 8 + n > len(data):
        return None, "header length is past the end of the file", 0
    try:
        header = json.loads(data[8:8 + n])
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, "header is not JSON", 0
    if not isinstance(header, dict):
        return None, "header is not a JSON object", 0
    body = len(data) - 8 - n
    params = 0
    for name, t in header.items():
        if name == "__metadata__":
            continue
        if not isinstance(t, dict) or t.get("dtype") not in DTYPE_BYTES or not isinstance(t.get("shape"), list) \
                or not isinstance(t.get("data_offsets"), list) or len(t["data_offsets"]) != 2:
            return None, f"tensor {name[:60]} has no valid dtype, shape and data_offsets", 0
        a, b = t["data_offsets"]
        count = math.prod(t["shape"]) if t["shape"] else 1
        if not (isinstance(a, int) and isinstance(b, int) and 0 <= a <= b <= body):
            return None, f"tensor {name[:60]} is outside the file", 0
        if t["dtype"] not in ("F4", "F6_E2M3", "F6_E3M2") and b - a != count * DTYPE_BYTES[t["dtype"]]:
            return None, f"tensor {name[:60]} size does not match its shape", 0
        params += count
    return header, None, params


def _type_problem(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    low = name.lower()
    if low.endswith(PICKLE_EXTENSIONS):
        return "pickle-based weights are refused; convert to safetensors"
    if low.endswith(".safetensors") or low.endswith(SIDE_FILES) or name in SIDE_NAMES:
        return None
    return "file type not allowed"


def inspect(files: list[dict], kind: str, licence_id: str | None, max_lora_rank: int) -> dict:
    """`files`: [{path, data (bytes or None when it could not be read), pinned (sha256 or None), hub_sha256 (or None)}].
    Returns {passed, checks, files, architecture, params_b, base_model, spec}. Never raises on bad input."""
    checks: list[dict] = []
    out_files = []

    def check(name: str, passed: bool, detail: str):
        checks.append({"check": name, "passed": passed, "detail": detail})

    type_problems = [f"{f['path']}: {p}" for f in files if (p := _type_problem(f["path"]))]
    content_pickles = [f["path"] for f in files if f.get("data") is not None and f["path"].lower().endswith(".safetensors")
                       and looks_like_pickle(f["data"])]
    weights = [f for f in files if f["path"].lower().endswith(".safetensors")]
    if not weights and not type_problems:
        type_problems.append("no .safetensors file")
    problems = type_problems + [f"{p}: pickle content under a .safetensors name" for p in content_pickles]
    check("file_types", not problems, "; ".join(problems[:5]) if problems else f"{len(weights)} safetensors file(s), {len(files) - len(weights)} side file(s)")

    missing = [f["path"] for f in files if f.get("data") is None]
    mismatched, unpinned = [], []
    for f in files:
        digest = sha256(f["data"]) if f.get("data") is not None else None
        out_files.append({"path": f["path"], "size": len(f["data"]) if f.get("data") is not None else None, "sha256": digest,
                          "pinned": bool(f.get("pinned"))})
        if digest is None:
            continue
        for want in (f.get("pinned"), f.get("hub_sha256")):
            if want and want.lower() != digest:
                mismatched.append(f["path"])
                break
        if not f.get("pinned") and not f.get("hub_sha256"):
            unpinned.append(f["path"])
    sha_ok = not missing and not mismatched and not any(p.endswith(".safetensors") for p in unpinned)
    detail = ("missing: " + ", ".join(missing[:5])) if missing else ("hash mismatch: " + ", ".join(mismatched[:5])) if mismatched \
        else ("weights without a pinned hash: " + ", ".join([p for p in unpinned if p.endswith(".safetensors")][:5])) \
        if not sha_ok else f"{len(files)} file(s) hashed" + (f"; {len(unpinned)} side file(s) recorded unpinned" if unpinned else "")
    check("sha256", sha_ok, detail)

    params, header_problems = 0, []
    for f in weights:
        if f.get("data") is None or f["path"] in content_pickles:
            continue
        _, problem, n = safetensors_header(f["data"])
        if problem:
            header_problems.append(f"{f['path']}: {problem}")
        params += n
    check("safetensors_header", not header_problems and bool(weights), "; ".join(header_problems[:3]) if header_problems
          else f"{params:,} parameters in {len(weights)} file(s)")

    def read_json(name: str) -> dict | None:
        f = next((x for x in files if x["path"].rsplit("/", 1)[-1] == name and x.get("data") is not None), None)
        try:
            return json.loads(f["data"]) if f else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    architecture = base_model = None
    spec = None
    if kind == "full":
        cfg = read_json("config.json")
        archs = (cfg or {}).get("architectures") or []
        architecture = archs[0] if archs and isinstance(archs[0], str) else None
        check("config", cfg is not None, "config.json read" if cfg is not None else "config.json is missing or not JSON")
        ok = architecture in SUPPORTED_ARCHITECTURES
        check("architecture", ok, f"{architecture} is supported" if ok else f"{architecture or 'no architecture'} is not one of "
              f"{', '.join(sorted(SUPPORTED_ARCHITECTURES))}")
        if cfg is not None and ok:
            hidden = int(cfg.get("hidden_size") or cfg.get("text_config", {}).get("hidden_size") or 4096)
            spec = BaseSpec(name="", hf_id="", architecture=architecture, params_b=round(params / 1e9, 3) or 0.001, hidden=hidden,
                            layers=int(cfg.get("num_hidden_layers") or cfg.get("text_config", {}).get("num_hidden_layers") or 32),
                            vocab=int(cfg.get("vocab_size") or cfg.get("text_config", {}).get("vocab_size") or 32000),
                            modality="vision" if "VL" in architecture or "vision_config" in cfg else "text",
                            moe="num_local_experts" in cfg or "num_experts" in cfg, template=TEMPLATES.get(architecture, "default"),
                            max_seq=int(cfg.get("max_position_embeddings") or 32768))
    else:
        cfg = read_json("adapter_config.json")
        check("config", cfg is not None, "adapter_config.json read" if cfg is not None else "adapter_config.json is missing or not JSON")
        if cfg is not None:
            base_model = cfg.get("base_model_name_or_path")
            base = by_hf_id(base_model)
            peft_ok = cfg.get("peft_type") == "LORA"
            rank = cfg.get("r")
            rank_ok = isinstance(rank, int) and 1 <= rank <= max_lora_rank
            ok = peft_ok and base is not None and rank_ok
            why = [] if peft_ok else ["peft_type must be LORA"]
            if base is None:
                why.append(f"base model {base_model!r} is not a catalogue base")
            if not rank_ok:
                why.append(f"rank {rank} is more than the serving limit {max_lora_rank}")
            architecture = base.architecture if base else None
            check("architecture", ok, f"LoRA rank {rank} on {base.name}" if ok else "; ".join(why))
        else:
            check("architecture", False, "no adapter_config.json")
    check("licence", bool(licence_id and licence_id.strip()), f"licence {licence_id}" if licence_id else "a licence is required")
    passed = all(c["passed"] for c in checks)
    return {"passed": passed, "checks": checks, "files": out_files, "architecture": architecture,
            "params_b": round(params / 1e9, 3), "base_model": base_model, "spec": spec.out() if spec else None}


def build_safetensors(tensors: dict[str, tuple[str, list[int]]], metadata: dict | None = None) -> bytes:
    """A small valid safetensors file (zeros), for fixtures and the in-browser demo."""
    header, offset, blobs = {}, 0, []
    for name, (dtype, shape) in tensors.items():
        size = (math.prod(shape) if shape else 1) * DTYPE_BYTES[dtype]
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [offset, offset + size]}
        blobs.append(b"\0" * size)
        offset += size
    if metadata:
        header["__metadata__"] = metadata
    raw = json.dumps(header, separators=(",", ":")).encode()
    raw += b" " * (-len(raw) % 8)
    return struct.pack("<Q", len(raw)) + raw + b"".join(blobs)
