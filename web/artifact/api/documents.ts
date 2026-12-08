// services/datasets.py (validate_jsonl) and services/documents.py (documents to training text). Text formats are
// read here; PDF, Word and zip files are listed as skipped, since the browser demo has no parser for them.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";

const ROLES = new Set(["system", "user", "assistant", "tool"]);
const MAX_ERRORS = 20, MAX_IMAGE_CHECKS = 200, MAX_IMAGES_PER_ROW = 8;
const IMAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".webp"];
export const KINDS = ["chat", "preference", "prompts", "text", "multimodal"];
export const FORMAT_KIND: Record<string, string> = { jsonl: "chat", documents: "chat", preference: "preference", prompts: "prompts", text: "text",
  multimodal: "multimodal" };
type Check = [string | null, number, string];

// Token counts are estimates (characters / 4), as in services/datasets.py.
const tokens = (t: string) => (t ? Math.max(1, Math.floor(t.length / 4)) : 0);
const isObj = (v: any) => v !== null && typeof v === "object" && !Array.isArray(v);

function messagesProblem(msgs: any, needAssistant: boolean): string | null {
  if (!Array.isArray(msgs) || !msgs.length) return "messages must be a non-empty list";
  for (const m of msgs) if (!isObj(m) || !ROLES.has(m.role) || typeof m.content !== "string") return "each message needs a role and string content";
  if (needAssistant && !msgs.some((m: Row) => m.role === "assistant")) return "no assistant message to learn from";
  return null;
}
const msgTokens = (msgs: Row[]) => msgs.reduce((n, m) => n + tokens(m.content), 0);

function chat(r: any): Check {
  if ("messages" in r) { const p = messagesProblem(r.messages, true); return [p, p ? 0 : msgTokens(r.messages), "chat"]; }
  if (typeof r.prompt === "string" && typeof r.completion === "string") return [null, tokens(r.prompt) + tokens(r.completion), "completion"];
  if (typeof r.text === "string" && r.text.trim()) return [null, tokens(r.text), "text"];
  return ["expected `messages`, `prompt` and `completion`, or `text`", 0, ""];
}
function reply(v: any): string | null {
  if (typeof v === "string") return v.trim() ? v : null;
  if (isObj(v) && v.role === "assistant" && typeof v.content === "string" && v.content.trim()) return v.content;
  return null;
}
function context(r: any): [string | null, number] {
  if (typeof r.prompt === "string") return r.prompt.trim() ? [null, tokens(r.prompt)] : ["prompt is empty", 0];
  if ("messages" in r) { const p = messagesProblem(r.messages, false); return p ? [p, 0] : [null, msgTokens(r.messages)]; }
  return ["expected `prompt` or `messages`", 0];
}
function preference(r: any): Check {
  const [p, n] = context(r);
  if (p) return [p, 0, ""];
  const c = reply(r.chosen), x = reply(r.rejected);
  if (c === null || x === null) return ["`chosen` and `rejected` must each be a non-empty string or an assistant message", 0, ""];
  if (c === x) return ["`chosen` and `rejected` are the same", 0, ""];
  return [null, n + tokens(c) + tokens(x), "pair"];
}
function prompts(r: any): Check {
  const [p, n] = context(r);
  if (p) return [p, 0, ""];
  if ("messages" in r && r.messages[r.messages.length - 1].role !== "user") return ["the last message must be the user's turn to answer", 0, ""];
  const ref = r.reference;
  if (ref !== undefined && ref !== null && typeof ref !== "string" && typeof ref !== "number") return ["`reference` must be a string or a number", 0, ""];
  return [null, n, ref !== undefined && ref !== null ? "with_reference" : "without_reference"];
}
const text = (r: any): Check => (typeof r.text === "string" && r.text.trim() ? [null, tokens(r.text), "text"] : ["expected `text`, a non-empty string", 0, ""]);
function multimodal(prefix: string | null) {
  return (r: any): Check => {
    const msgs = r.messages;
    if (!Array.isArray(msgs) || !msgs.length) return ["messages must be a non-empty list", 0, ""];
    let n = 0;
    const images: string[] = [];
    for (const m of msgs) {
      if (!isObj(m) || !ROLES.has(m.role)) return ["each message needs a role", 0, ""];
      const c = m.content;
      if (typeof c === "string") { n += tokens(c); continue; }
      if (!Array.isArray(c) || !c.length) return ["content must be a string or a non-empty list of parts", 0, ""];
      for (const part of c) {
        if (!isObj(part)) return ["each content part must be an object", 0, ""];
        if (part.type === "text" && typeof part.text === "string") n += tokens(part.text);
        else if (part.type === "image" && typeof part.image === "string") images.push(part.image);
        else return ["parts are {type: text, text} or {type: image, image: uri}", 0, ""];
      }
    }
    if (!msgs.some((m: Row) => m.role === "assistant")) return ["no assistant message to learn from", 0, ""];
    if (!images.length) return ["no image in the conversation", 0, ""];
    if (images.length > MAX_IMAGES_PER_ROW) return [`more than ${MAX_IMAGES_PER_ROW} images`, 0, ""];
    for (const uri of images) {
      if (!IMAGE_EXTENSIONS.some((e) => uri.toLowerCase().endsWith(e))) return [`images must be ${IMAGE_EXTENSIONS.join(", ")}`, 0, ""];
      if (prefix !== null && (!uri.startsWith(prefix) || uri.includes(".."))) return ["image URIs must be under the project's own storage prefix", 0, ""];
    }
    r._images = images;
    return [null, n + 256 * images.length, "images"];
  };
}

// services/datasets.py validate_jsonl: counts, token estimate and the first problems by line number, never row content.
export function validateJsonl(lines: string[], kind = "chat", prefix: string | null = null, exists: ((uri: string) => boolean) | null = null) {
  const check = ({ chat, preference, prompts, text, multimodal: multimodal(prefix) } as Record<string, (r: any) => Check>)[kind];
  let rows = 0, errorCount = 0, total = 0, longest = 0;
  const errors: Row[] = [];
  const shape: Record<string, number> = kind === "chat" ? { chat: 0, completion: 0, text: 0 } : {};
  const seen: string[] = [];
  lines.forEach((line, i) => {
    if (!line.trim()) return;
    let record: any, res: Check;
    try { record = JSON.parse(line); res = isObj(record) ? check(record) : ["not a JSON object", 0, ""]; } catch { res = ["invalid JSON", 0, ""]; }
    const [problem, n, bucket] = res;
    if (problem) {
      errorCount++;
      if (errors.length < MAX_ERRORS) errors.push({ line: i + 1, reason: problem });
      return;
    }
    if (kind === "multimodal" && exists) {
      let missing = false;
      for (const uri of record._images as string[]) {
        if (seen.includes(uri) || seen.length >= MAX_IMAGE_CHECKS) continue;
        seen.push(uri);
        if (!exists(uri)) missing = true;
      }
      if (missing) {
        errorCount++;
        if (errors.length < MAX_ERRORS) errors.push({ line: i + 1, reason: "an image is not in storage" });
        return;
      }
    }
    rows++; total += n; longest = Math.max(longest, n);
    shape[bucket] = (shape[bucket] ?? 0) + 1;
  });
  if (rows === 0 && !errorCount) { errors.push({ line: 0, reason: "file is empty" }); errorCount = 1; }
  return { kind, valid_rows: rows, error_count: errorCount, errors, shape, token_estimate: total, max_row_tokens: longest,
    avg_row_tokens: rows ? Math.round((total / rows) * 10) / 10 : 0 };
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
