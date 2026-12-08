"""Turn every readable file in a folder into a training dataset for train_lora.py. Runs on your own computer; the
files are read locally and never uploaded.

    python prepare_folder.py "C:\\Users\\you\\Documents\\notes"                 # Windows
    python prepare_folder.py ~/Documents/notes --out my-data.jsonl              # macOS / Linux

Reads, in every sub-folder:
  .txt .md .rst .html .htm   text (HTML tags removed)
  .pdf                       text layer (needs `pip install pypdf`; scanned PDFs without text are skipped)
  .docx                      paragraphs and tables (needs `pip install python-docx`)
  .csv .tsv                  one line per row, "column: value" pairs
  .json .jsonl               chat datasets are kept as they are ({"messages": ...} or {"prompt", "completion"});
                             anything else is flattened to text
Anything else (images, audio, .doc, .xlsx, ...) is listed as skipped.

Writes:
  <out>                one JSON object per line: {"text": "..."} chunks of about --words words, plus any chat or
                       prompt/completion records found as they are
  <out>.report.json    every file, how many chunks it gave, or why it was skipped
"""
import argparse
import csv
import html
import json
import re
import sys
from pathlib import Path

TEXT = {".txt", ".md", ".markdown", ".rst", ".html", ".htm"}


def read_pdf(p: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError("install pypdf to read PDFs: pip install pypdf")
    return "\n\n".join((page.extract_text() or "") for page in PdfReader(str(p)).pages)


def read_docx(p: Path) -> str:
    try:
        import docx
    except ImportError:
        raise RuntimeError("install python-docx to read Word files: pip install python-docx")
    d = docx.Document(str(p))
    parts = [para.text for para in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if p.suffix.lower() in (".html", ".htm"):
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return text


def read_table(p: Path) -> str:
    delim = "\t" if p.suffix.lower() == ".tsv" else ","
    rows = list(csv.DictReader(read_text(p).splitlines(), delimiter=delim))
    return "\n".join("; ".join(f"{k}: {v}" for k, v in r.items() if k and v) for r in rows)


def flatten(obj, prefix="") -> list[str]:
    if isinstance(obj, dict):
        return [s for k, v in obj.items() for s in flatten(v, f"{prefix}{k}: " if not prefix else f"{prefix}{k} ")]
    if isinstance(obj, list):
        return [s for v in obj for s in flatten(v, prefix)]
    return [f"{prefix}{obj}"] if obj not in (None, "") else []


def read_json(p: Path) -> tuple[list[dict], str]:
    """Chat records found as they are, and any other content flattened to text."""
    records, other = [], []
    text = read_text(p)
    items = [json.loads(l) for l in text.splitlines() if l.strip()] if p.suffix.lower() == ".jsonl" else [json.loads(text)]
    if len(items) == 1 and isinstance(items[0], list):
        items = items[0]
    for it in items:
        if isinstance(it, dict) and ("messages" in it or ("prompt" in it and "completion" in it)):
            records.append({k: it[k] for k in ("messages", "prompt", "completion") if k in it})
        else:
            other.extend(flatten(it))
    return records, "\n".join(other)


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def chunks(text: str, words: int, overlap: int) -> list[str]:
    """Split on paragraphs into pieces of about `words` words, with a small overlap so no idea is cut in half."""
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    out, cur = [], []
    for para in paras:
        w = para.split()
        while len(w) > words:                                  # a very long paragraph: cut it
            if cur:
                out.append(" ".join(cur))
                cur = cur[-overlap:] if overlap else []
            out.append(" ".join(w[:words]))
            w = w[words - overlap:] if overlap else w[words:]
        if len(cur) + len(w) > words and cur:
            out.append(" ".join(cur))
            cur = cur[-overlap:] if overlap else []
        cur.extend(w)
    if cur:
        out.append(" ".join(cur))
    return [c for c in out if len(c.split()) >= 20]            # drop scraps (page numbers, headers)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--out", default="folder-data.jsonl")
    ap.add_argument("--words", type=int, default=300, help="words per chunk (about 400 tokens)")
    ap.add_argument("--overlap", type=int, default=30)
    args = ap.parse_args()
    root = Path(args.folder).expanduser()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")
    report, lines = [], []
    for p in sorted(x for x in root.rglob("*") if x.is_file()):
        ext = p.suffix.lower()
        entry = {"file": str(p.relative_to(root))}
        try:
            records, text = [], ""
            if ext in TEXT:
                text = read_text(p)
            elif ext == ".pdf":
                text = read_pdf(p)
            elif ext == ".docx":
                text = read_docx(p)
            elif ext in (".csv", ".tsv"):
                text = read_table(p)
            elif ext in (".json", ".jsonl"):
                records, text = read_json(p)
            else:
                entry["skipped"] = f"{ext or 'no extension'} is not a text format"
                report.append(entry)
                continue
            pieces = chunks(clean(text), args.words, args.overlap) if text else []
            lines.extend(records)
            lines.extend({"text": c} for c in pieces)
            entry.update(chunks=len(pieces), records=len(records), words=len(clean(text).split()))
            if not pieces and not records:
                entry["skipped"] = "no text found (a scanned PDF or an empty file?)"
        except Exception as e:                                   # one bad file should not stop the rest
            entry["skipped"] = f"could not read: {e}"
        report.append(entry)
    out = Path(args.out)
    with out.open("w", encoding="utf-8") as f:
        for l in lines:
            f.write(json.dumps(l, ensure_ascii=False) + "\n")
    Path(str(out) + ".report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    used = [r for r in report if "skipped" not in r]
    print(f"{len(report)} files: {len(used)} used, {len(report) - len(used)} skipped")
    for r in report:
        if "skipped" in r:
            print(f"  skipped {r['file']}: {r['skipped']}")
    total = sum(r.get("words", 0) for r in used)
    print(f"{len(lines)} training examples, about {total:,} words, written to {out}")
    if not lines:
        sys.exit("Nothing to train on.")


if __name__ == "__main__":
    main()
