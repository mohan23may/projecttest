// products/inference/sampling.py: sampling, logprobs, structured outputs, reasoning and image fields of a data-plane
// request, checked the way vLLM v0.35.0 checks them (the bounds and their vllm/ sources are in the Python module).
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { Row } from "./core";

const GwErr = A.GatewayError;
export const MAX_STOP = 4, MAX_LOGPROBS = 20, MAX_N = 8, MAX_LOGIT_BIAS = 300;
export const REASONING_EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
export const STRUCTURED_KINDS = ["json", "regex", "choice", "grammar", "json_object", "structural_tag"];
export const MAX_SCHEMA_BYTES = 64 * 1024, MAX_REGEX_CHARS = 4096, MAX_CHOICES = 256, MAX_CHOICE_CHARS = 1024;
export const MAX_IMAGES = 4, MAX_IMAGE_URL_CHARS = 20 * 1024 * 1024;
const REMOVED_GUIDED = ["guided_json", "guided_regex", "guided_choice", "guided_grammar", "guided_decoding_backend", "guided_whitespace_pattern"];
const INT64_MAX = 2n ** 63n - 1n, INT64_MIN = -(2n ** 63n);

export const bad = (message: string, param: string | null = null, code = "invalid_request") =>
  new GwErr(400, code, message, param ? { param } : {});

const isNum = (v: any) => typeof v === "number" && Number.isFinite(v);
const g = (x: number) => String(x);

function num(body: Row, name: string, lo: number | null, hi: number | null, loOpen = false): number | null {
  const v = body[name];
  if (v == null) return null;
  if (!isNum(v)) throw bad(`${name} must be a finite number`, name);
  if (lo !== null && (loOpen ? v <= lo : v < lo)) throw bad(`${name} must be ${loOpen ? "above" : "at least"} ${g(lo)}, got ${v}`, name);
  if (hi !== null && v > hi) throw bad(`${name} must be at most ${g(hi)}, got ${v}`, name);
  return v;
}

function int(body: Row, name: string, lo: number | null, hi: number | null): number | null {
  const v = body[name];
  if (v == null) return null;
  if (!isNum(v) || !Number.isInteger(v)) throw bad(`${name} must be an integer`, name);
  if ((lo !== null && v < lo) || (hi !== null && v > hi)) throw bad(`${name} must be between ${lo} and ${hi}, got ${v}`, name);
  return v;
}

export function sampling(body: Row, completion = false): Row {
  for (const k of REMOVED_GUIDED) if (k in body) throw bad(`${k} was removed from vLLM and would be ignored; use structured_outputs or response_format`, k, "unsupported_parameter");
  if ("priority" in body) throw bad("priority is set by the gateway from service_tier", "priority", "unsupported_parameter");
  const out: Row = {};
  const t = num(body, "temperature", 0, 2); if (t !== null) out.temperature = t;
  const p = num(body, "top_p", 0, 1, true); if (p !== null) out.top_p = p;
  const k = int(body, "top_k", -1, null); if (k !== null) out.top_k = k;
  const m = num(body, "min_p", 0, 1); if (m !== null) out.min_p = m;
  for (const name of ["presence_penalty", "frequency_penalty"]) { const v = num(body, name, -2, 2); if (v !== null) out[name] = v; }
  const r = num(body, "repetition_penalty", 0, null, true); if (r !== null) out.repetition_penalty = r;
  if (body.seed != null) {
    const s = body.seed;
    if (!isNum(s) || !Number.isInteger(s) || BigInt(s) > INT64_MAX || BigInt(s) < INT64_MIN)
      throw bad("seed must be between -9223372036854775808 and 9223372036854775807", "seed");
    out.seed = s;
  }
  const stop = body.stop;
  if (stop != null && !(Array.isArray(stop) && !stop.length)) {
    const stops = typeof stop === "string" ? [stop] : stop;
    if (!Array.isArray(stops) || !stops.every((x: any) => typeof x === "string")) throw bad("stop must be a string or a list of strings", "stop");
    if (stops.length > MAX_STOP) throw bad(`stop takes at most ${MAX_STOP} strings`, "stop");
    if (stops.some((x: string) => !x)) throw bad("stop cannot contain an empty string", "stop");
    out.stop = stops;
  }
  const lb = body.logit_bias;
  if (lb != null) {
    if (typeof lb !== "object" || Array.isArray(lb)) throw bad("logit_bias must map token ids to numbers", "logit_bias");
    if (Object.keys(lb).length > MAX_LOGIT_BIAS) throw bad(`logit_bias takes at most ${MAX_LOGIT_BIAS} entries`, "logit_bias");
    const clean: Row = {};
    for (const [tok, bias] of Object.entries(lb)) {
      if (!/^\s*[+-]?\d+\s*$/.test(tok)) throw bad(`logit_bias key '${tok}' is not a token id`, "logit_bias");
      const tid = parseInt(tok, 10);
      if (tid < 0 || !isNum(bias)) throw bad("logit_bias maps non-negative token ids to finite numbers", "logit_bias");
      clean[String(tid)] = Math.max(-100, Math.min(100, bias as number));
    }
    if (Object.keys(clean).length) out.logit_bias = clean;
  }
  const n = int(body, "n", 1, MAX_N);
  if (n !== null) {
    if (n > 1 && (out.temperature ?? 1) < 1e-5) throw bad(`n must be 1 when using greedy sampling, got ${n}`, "n");
    if (n > 1 && body.stream) throw bad("n above 1 is offered without streaming", "n", "unsupported_parameter");
    out.n = n;
  }
  if (completion) {
    const lp = int(body, "logprobs", 0, MAX_LOGPROBS);
    if (lp !== null) { out.logprobs = true; out.top_logprobs = lp; }
    return out;
  }
  const logprobs = body.logprobs;
  if (logprobs != null && typeof logprobs !== "boolean") throw bad("logprobs must be true or false", "logprobs");
  const top = int(body, "top_logprobs", 0, MAX_LOGPROBS);
  if (top && !logprobs) throw bad("when using top_logprobs, logprobs must be set to true", "top_logprobs");
  if (logprobs) { out.logprobs = true; out.top_logprobs = top || 0; }
  return out;
}

export function maxTokens(body: Row, names: string[], dflt = 256): number {
  for (const n of names) if (body[n] != null) return int(body, n, 1, null) as number;
  return dflt;
}

export function reasoning(body: Row): [string | null, boolean] {
  let effort = body.reasoning_effort ?? null;
  if (effort == null && body.reasoning && typeof body.reasoning === "object") effort = body.reasoning.effort ?? null;
  if (effort != null && !REASONING_EFFORTS.includes(effort)) throw bad(`reasoning_effort must be one of ['${REASONING_EFFORTS.join("', '")}']`, "reasoning_effort");
  const inc = body.include_reasoning ?? true;
  if (typeof inc !== "boolean") throw bad("include_reasoning must be true or false", "include_reasoning");
  return [effort, inc];
}

export function cacheSalt(body: Row): string | null {
  const s = body.cache_salt;
  if (s == null) return null;
  if (typeof s !== "string" || !s || s.length > 128 || /[@/\\\x00]/.test(s))
    throw bad("cache_salt must be 1 to 128 characters and must not contain '@', '/', '\\' or NUL", "cache_salt");
  return s;
}

const size = (v: any) => new TextEncoder().encode(typeof v === "string" ? v : JSON.stringify(v)).length;

export function structured(body: Row, rf: Row | null, schemaCheck: (s: any) => any): Row | null {
  const so = body.structured_outputs;
  let out: Row = {};
  if (so != null) {
    if (typeof so !== "object" || Array.isArray(so)) throw bad("structured_outputs must be an object", "structured_outputs");
    const allowed = [...STRUCTURED_KINDS, "disable_any_whitespace", "disable_additional_properties", "whitespace_pattern"];
    const unknown = Object.keys(so).filter((k) => !allowed.includes(k)).sort();
    if (unknown.length) throw bad(`structured_outputs does not take ['${unknown.join("', '")}']`, "structured_outputs");
    out = Object.fromEntries(STRUCTURED_KINDS.filter((k) => so[k] != null).map((k) => [k, so[k]]));
    for (const opt of ["disable_any_whitespace", "disable_additional_properties"]) if (opt in so) {
      if (typeof so[opt] !== "boolean") throw bad(`structured_outputs.${opt} must be true or false`, "structured_outputs");
      out[opt] = so[opt];
    }
    if (so.whitespace_pattern != null) out.whitespace_pattern = String(so.whitespace_pattern).slice(0, MAX_REGEX_CHARS);
  }
  const f = rf ?? {};
  if (["json_schema", "json_object", "structural_tag"].includes(f.type)) {
    for (const k of STRUCTURED_KINDS) delete out[k];
    if (f.type === "json_schema") {
      if (!f.json_schema || typeof f.json_schema !== "object") throw bad("When response_format type is 'json_schema', the 'json_schema' field must be provided", "response_format");
      out.json = f.json_schema.schema;
    } else if (f.type === "json_object") out.json_object = true;
    else out.structural_tag = JSON.stringify(f);
  }
  const kinds = STRUCTURED_KINDS.filter((k) => k in out);
  if (!kinds.length) return null;
  if (kinds.length > 1) throw bad(`You can only use one kind of structured outputs constraint, got ['${kinds.join("', '")}']`, "structured_outputs");
  const k = kinds[0];
  let v = out[k];
  if (k === "json") {
    if (typeof v === "string") { try { v = JSON.parse(v); } catch { throw bad("structured_outputs.json is not valid JSON", "structured_outputs"); } }
    if (size(v) > MAX_SCHEMA_BYTES) throw bad(`The JSON schema is larger than ${MAX_SCHEMA_BYTES / 1024} KiB`, "structured_outputs");
    out.json = schemaCheck(v);
  } else if (k === "json_object") {
    if (v !== true) throw bad("structured_outputs.json_object must be true", "structured_outputs");
  } else if (k === "regex") {
    if (typeof v !== "string" || !v || v.length > MAX_REGEX_CHARS) throw bad(`structured_outputs.regex must be a string of 1 to ${MAX_REGEX_CHARS} characters`, "structured_outputs");
  } else if (k === "choice") {
    if (!Array.isArray(v) || !v.length || v.length > MAX_CHOICES || !v.every((c: any) => typeof c === "string" && c.length > 0 && c.length <= MAX_CHOICE_CHARS))
      throw bad(`structured_outputs.choice must list 1 to ${MAX_CHOICES} non-empty strings of at most ${MAX_CHOICE_CHARS} characters`, "structured_outputs");
  } else if (typeof v !== "string" || !v || size(v) > MAX_SCHEMA_BYTES) {
    throw bad(`structured_outputs.${k} must be a string of at most ${MAX_SCHEMA_BYTES / 1024} KiB`, "structured_outputs");
  }
  return out;
}

export function images(content: any): string[] {
  if (!Array.isArray(content)) return [];
  const urls: string[] = [];
  for (const p of content) {
    if (p && typeof p === "object" && p.type === "image_url") {
      const iu = p.image_url;
      const url = iu && typeof iu === "object" ? iu.url : iu;
      if (typeof url !== "string" || !(url.startsWith("https://") || url.startsWith("data:image/"))) throw bad("image_url.url must be an https URL or a data:image/... URL", "messages");
      if (url.length > MAX_IMAGE_URL_CHARS) throw bad("An image is larger than the request limit", "messages");
      urls.push(url);
    } else if (p && typeof p === "object" && ["input_audio", "video_url", "audio_url", "file"].includes(p.type)) {
      throw bad(`Content parts of type '${p.type}' are not offered`, "messages", "unsupported_parameter");
    }
  }
  return urls;
}
