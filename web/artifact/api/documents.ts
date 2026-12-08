// services/datasets.py (validate_jsonl) and services/documents.py (documents to training text). Text formats are
// read here; PDF, Word and zip files are listed as skipped, since the browser demo has no parser for them.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";

const ROLES = new Set(["system", "user", "assistant", "tool"]);
const MAX_ERRORS = 20;

function check(record: any): string | null {
  if (record === null || typeof record !== "object" || Array.isArray(record)) return "not a JSON object";
  if ("messages" in record) {
    const msgs = record.messages;
    if (!Array.isArray(msgs) || !msgs.length) return "messages must be a non-empty list";
    for (const m of msgs)
      if (m === null || typeof m !== "object" || !ROLES.has(m.role) || typeof m.content !== "string") return "each message needs a role and string content";
    if (!msgs.some((m: Row) => m.role === "assistant")) return "no assistant message to learn from";
    return null;
  }
  if (typeof record.prompt === "string" && typeof record.completion === "string") return null;
  if (typeof record.text === "string" && record.text.trim()) return null;
  return "expected `messages`, `prompt` and `completion`, or `text`";
}

export function validateJsonl(lines: string[]) {
  let rows = 0, errorCount = 0;
  const errors: Row[] = [];
  const shape = { chat: 0, completion: 0, text: 0 };
  lines.forEach((line, i) => {
    if (!line.trim()) return;
    let record: any, problem: string | null;
    try { record = JSON.parse(line); problem = check(record); } catch { problem = "invalid JSON"; }
    if (problem) {
      errorCount++;
      if (errors.length < MAX_ERRORS) errors.push({ line: i + 1, reason: problem });
      return;
    }
    rows++;
    shape["messages" in record ? "chat" : "prompt" in record ? "completion" : "text"]++;
  });
  if (rows === 0 && !errorCount) { errors.push({ line: 0, reason: "file is empty" }); errorCount = 1; }
  return { valid_rows: rows, error_count: errorCount, errors, shape };
}

const TEXT = [".txt", ".md", ".markdown", ".rst", ".html", ".htm"];
export const DOCUMENT_EXTENSIONS = [...TEXT, ".pdf", ".docx", ".csv", ".tsv", ".json", ".jsonl", ".zip"];

function decode(raw: Uint8Array): string {
  let s = new TextDecoder("utf-8").decode(raw);
  if (s.charCodeAt(0) === 0xfeff) s = s.slice(1);
  return s;
}

function unescapeHtml(s: string): string {
  return s.replace(/&(#\d+|#x[0-9a-f]+|amp|lt|gt|quot|apos|nbsp);/gi, (m, e: string) => {
    const k = e.toLowerCase();
    if (k[0] === "#") return String.fromCodePoint(k[1] === "x" ? parseInt(k.slice(2), 16) : parseInt(k.slice(1), 10));
    return ({ amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " } as Row)[k] ?? m;
  });
}

function flatten(obj: any, prefix = ""): string[] {
  if (obj !== null && typeof obj === "object" && !Array.isArray(obj)) return Object.entries(obj).flatMap(([k, v]) => flatten(v, `${prefix}${k}: `));
  if (Array.isArray(obj)) return obj.flatMap((v) => flatten(v, prefix));
  return obj === null || obj === "" || obj === undefined ? [] : [`${prefix}${typeof obj === "boolean" ? (obj ? "True" : "False") : obj}`];
}

function csvRows(text: string, delim: string): Row[] {
  const rows: string[][] = [];
  let row: string[] = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === delim) { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += c;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  const [header, ...body] = rows;
  if (!header) return [];
  return body.map((r) => Object.fromEntries(header.map((h, i) => [h, r[i] ?? ""])));
}

export function extract(name: string, raw: Uint8Array): [Row[], string] {
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 ? name.slice(dot).toLowerCase() : "";
  if (TEXT.includes(ext)) {
    let text = decode(raw);
    if (ext === ".html" || ext === ".htm") text = unescapeHtml(text.replace(/<(script|style)[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]+>/g, " "));
    return [[], text];
  }
  if (ext === ".pdf" || ext === ".docx") throw new Error(`${ext} files cannot be read in the browser demo`);
  if (ext === ".csv" || ext === ".tsv")
    return [[], csvRows(decode(raw), ext === ".tsv" ? "\t" : ",").map((r) => Object.entries(r).filter(([k, v]) => k && v).map(([k, v]) => `${k}: ${v}`).join("; ")).join("\n")];
  if (ext === ".json" || ext === ".jsonl") {
    const text = decode(raw);
    let items: any[] = ext === ".jsonl" ? text.split(/\r?\n/).filter((l) => l.trim()).map((l) => JSON.parse(l)) : [JSON.parse(text)];
    if (items.length === 1 && Array.isArray(items[0])) items = items[0];
    const records: Row[] = [], other: string[] = [];
    for (const it of items) {
      if (it && typeof it === "object" && !Array.isArray(it) && ("messages" in it || ("prompt" in it && "completion" in it))) {
        const r: Row = {};
        for (const k of ["messages", "prompt", "completion"]) if (k in it) r[k] = it[k];
        records.push(r);
      } else other.push(...flatten(it));
    }
    return [records, other.join("\n")];
  }
  throw new Error(`${ext || "no extension"} is not a text format`);
}

export function clean(text: string): string {
  text = text.replace(/\r\n/g, "\n").replace(/\x00/g, "");
  text = text.replace(/[ \t]+/g, " ");
  return text.replace(/\n\s*\n\s*\n+/g, "\n\n").trim();
}

export function chunks(text: string, words = 300, overlap = 30): string[] {
  const paras = text.split("\n\n").map((p) => p.trim()).filter(Boolean);
  const out: string[] = [];
  let cur: string[] = [];
  for (const para of paras) {
    let w = para.split(/\s+/).filter(Boolean);
    while (w.length > words) {
      if (cur.length) { out.push(cur.join(" ")); cur = cur.slice(-overlap); }
      out.push(w.slice(0, words).join(" "));
      w = w.slice(words - overlap);
    }
    if (cur.length + w.length > words && cur.length) { out.push(cur.join(" ")); cur = cur.slice(-overlap); }
    cur.push(...w);
  }
  if (cur.length) out.push(cur.join(" "));
  return out.filter((c) => c.split(/\s+/).filter(Boolean).length >= 20);
}

export function convertDocuments(filename: string, raw: Uint8Array): { records: Row[]; report: Row } {
  if (filename.toLowerCase().endsWith(".zip")) throw new Error("zip files cannot be unpacked in the browser demo; upload one text file");
  const records: Row[] = [];
  const report: Row = { files: [], skipped: [], words: 0 };
  try {
    const [found, text] = extract(filename, raw);
    const pieces = text ? chunks(clean(text)) : [];
    if (!pieces.length && !found.length) report.skipped.push({ file: filename, reason: "no text found (a scanned PDF or an empty file?)" });
    else {
      records.push(...found, ...pieces.map((c) => ({ text: c })));
      const words = clean(text).split(/\s+/).filter(Boolean).length;
      report.words += words;
      report.files.push({ file: filename, chunks: pieces.length, records: found.length, words });
    }
  } catch (e) {
    report.skipped.push({ file: filename, reason: String((e as Error).message).slice(0, 200) });
  }
  return { records, report };
}
