"""Turns uploaded documents into training text (the `documents` dataset format).

Accepts a single file or a .zip of a folder. Reads .txt .md .rst .html .pdf .docx .csv .tsv .json .jsonl; anything
else in a zip is listed as skipped. Text is cut into chunks of about 300 words, each becoming a {"text": ...} record;
chat or prompt/completion records found in .json/.jsonl files are kept as they are.

The same rules as `examples/qwen-finetune/prepare_folder.py`, so a dataset made in the console and one made on the
command line train the same way. The text is kept only in the dataset's own storage location.
"""
import csv
import html
import io
import json
import re
import zipfile
from pathlib import PurePosixPath

TEXT = {".txt", ".md", ".markdown", ".rst", ".html", ".htm"}
DOCUMENT_EXTENSIONS = TEXT | {".pdf", ".docx", ".csv", ".tsv", ".json", ".jsonl", ".zip"}
MAX_FILES = 2000
MAX_UNPACKED_BYTES = 2 * 1024 ** 3


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _pdf(raw: bytes) -> str:
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(raw))
    if r.is_encrypted:
        r.decrypt("")                      # owner-password PDFs open without a password; others fail and are skipped
    return "\n\n".join((p.extract_text() or "") for p in r.pages)


def _docx(raw: bytes) -> str:
    import docx
    d = docx.Document(io.BytesIO(raw))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        parts += [" | ".join(c.text.strip() for c in row.cells) for row in t.rows]
    return "\n".join(parts)


def _flatten(obj, prefix="") -> list[str]:
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in _flatten(v, f"{prefix}{k}: ")]
    if isinstance(obj, list):
        return [s for v in obj for s in _flatten(v, prefix)]
    return [f"{prefix}{obj}"] if obj not in (None, "") else []


def _json(raw: bytes, jsonl: bool) -> tuple[list[dict], str]:
    text = _decode(raw)
    items = [json.loads(l) for l in text.splitlines() if l.strip()] if jsonl else [json.loads(text)]
    if len(items) == 1 and isinstance(items[0], list):
        items = items[0]
    records, other = [], []
    for it in items:
        if isinstance(it, dict) and ("messages" in it or ("prompt" in it and "completion" in it)):
            records.append({k: it[k] for k in ("messages", "prompt", "completion") if k in it})
        else:
            other += _flatten(it)
    return records, "\n".join(other)


def extract(name: str, raw: bytes) -> tuple[list[dict], str]:
    ext = PurePosixPath(name).suffix.lower()
    if ext in TEXT:
        text = _decode(raw)
        if ext in (".html", ".htm"):
            text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
            text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        return [], text
    if ext == ".pdf":
        return [], _pdf(raw)
    if ext == ".docx":
        return [], _docx(raw)
    if ext in (".csv", ".tsv"):
        rows = csv.DictReader(_decode(raw).splitlines(), delimiter="\t" if ext == ".tsv" else ",")
        return [], "\n".join("; ".join(f"{k}: {v}" for k, v in r.items() if k and v) for r in rows)
    if ext in (".json", ".jsonl"):
        return _json(raw, ext == ".jsonl")
    raise ValueError(f"{ext or 'no extension'} is not a text format")


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def chunks(text: str, words: int = 300, overlap: int = 30) -> list[str]:
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    out, cur = [], []
    for para in paras:
        w = para.split()
        while len(w) > words:
            if cur:
                out.append(" ".join(cur))
                cur = cur[-overlap:]
            out.append(" ".join(w[:words]))
            w = w[words - overlap:]
        if len(cur) + len(w) > words and cur:
            out.append(" ".join(cur))
            cur = cur[-overlap:]
        cur.extend(w)
    if cur:
        out.append(" ".join(cur))
    return [c for c in out if len(c.split()) >= 20]


def convert(filename: str, raw: bytes) -> tuple[list[dict], dict]:
    """Records for training, and a report: files used (with chunk counts) and files skipped (with the reason)."""
    files: list[tuple[str, bytes]] = []
    if filename.lower().endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members = [m for m in z.infolist() if not m.is_dir() and not PurePosixPath(m.filename).name.startswith(".")
                       and "__MACOSX" not in m.filename]
            if len(members) > MAX_FILES:
                raise ValueError(f"the zip has {len(members)} files; at most {MAX_FILES}")
            if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
                raise ValueError("the zip unpacks to more than 2 GB")
            files = [(m.filename, z.read(m)) for m in members]
    else:
        files = [(filename, raw)]
    records, report = [], {"files": [], "skipped": [], "words": 0}
    for name, data in sorted(files):
        try:
            found, text = extract(name, data)
            pieces = chunks(clean(text)) if text else []
        except Exception as e:                              # one unreadable file does not stop the rest
            report["skipped"].append({"file": name, "reason": str(e)[:200]})
            continue
        if not pieces and not found:
            report["skipped"].append({"file": name, "reason": "no text found (a scanned PDF or an empty file?)"})
            continue
        records += found + [{"text": c} for c in pieces]
        words = len(clean(text).split())
        report["words"] += words
        report["files"].append({"file": name, "chunks": len(pieces), "records": len(found), "words": words})
    return records, report
