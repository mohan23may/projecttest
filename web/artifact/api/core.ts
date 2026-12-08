// Core of the in-browser API: errors in the API's envelope, routing, request validation in FastAPI's 422 shape,
// ids, times and pagination.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { hex, randomBytes } from "./hash";

export type Row = Record<string, any>;

export class HttpError extends Error {
  constructor(public status: number, public body: any, public headers: Record<string, string> = {}) {
    super(typeof body?.error?.message === "string" ? body.error.message : `HTTP ${status}`);
  }
}

// perm.deny: HTTPException(status, {"code", "message"}) rendered as {"error": {...}}.
export function deny(code: string, message: string, status = 403): never {
  throw new HttpError(status, { error: { code, message } });
}

export type Reply = { status: number; body?: any; text?: string; contentType?: string; headers?: Record<string, string>;
  stream?: ReadableStream<Uint8Array> };

export const json = (body: any, status = 200, headers: Record<string, string> = {}): Reply => ({ status, body, headers });
export const noContent = (): Reply => ({ status: 204 });
export const plain = (text: string, contentType = "text/plain; charset=utf-8", headers: Record<string, string> = {}): Reply =>
  ({ status: 200, text, contentType, headers });

// ------------------------------------------------------------------ ids and time

export function uuid(): string {
  const b = randomBytes(16);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = hex(b);
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export const hexToken = (bytes: number) => hex(randomBytes(bytes));

// Real time in seconds (the console's own timestamps).
export const wall = () => Date.now() / 1000;

// A time as the API writes it: datetime.isoformat() of an aware UTC datetime.
export function iso(t: number | null | undefined): string | null {
  if (t === null || t === undefined) return null;
  const d = new Date(Math.round(t * 1000));
  const s = d.toISOString();               // 2026-12-08T10:00:00.123Z
  return s.slice(0, 19) + "." + s.slice(20, 23) + "000+00:00";
}

export function isoDate(t: number): string {
  return new Date(t * 1000).toISOString().slice(0, 10);
}

// Parses an ISO date or datetime as FastAPI does for `datetime` query parameters; naive means UTC.
export function parseTime(s: string): number | null {
  if (!s) return null;
  let v = s.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(v)) v += "T00:00:00";
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(v)) v = v.replace(" ", "T") + "Z";
  const ms = Date.parse(v.replace(" ", "T"));
  return Number.isNaN(ms) ? null : ms / 1000;
}

export function dayStart(t: number): number {
  return Math.floor(t / 86400) * 86400;
}

// ------------------------------------------------------------------ pagination (routers/common.page)

export const MAX_LIMIT = 100;

export function page<T>(rows: T[], limit: number, cursor: string | null | undefined, render: (r: T) => any) {
  let offset = 0;
  if (cursor) {
    if (!/^\s*[+-]?\d+\s*$/.test(cursor)) deny("invalid_request", "Bad cursor", 422);
    offset = parseInt(cursor, 10);
  }
  if (offset < 0) deny("invalid_request", "Bad cursor", 422);
  const slice = rows.slice(offset, offset + limit + 1);
  const more = slice.length > limit;
  return { items: slice.slice(0, limit).map(render), next_cursor: more ? String(offset + limit) : null };
}

// ------------------------------------------------------------------ sorting helpers

export function by<T>(...keys: ((r: T) => any)[]) {
  return (a: T, b: T) => {
    for (const k of keys) {
      const x = k(a), y = k(b);
      if (x === y) continue;
      if (x === null || x === undefined) return -1;
      if (y === null || y === undefined) return 1;
      return x < y ? -1 : 1;
    }
    return 0;
  };
}

export const desc = <T>(k: (r: T) => any) => (r: T) => { const v = k(r); return typeof v === "number" ? -v : v; };

export function sortedStrings(xs: Iterable<string>): string[] {
  return Array.from(xs).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}

// Python's repr of a sorted list of strings, for messages such as "Not in the organisation plan: ['x']".
export function pyList(xs: string[]): string {
  return "[" + xs.map((x) => `'${x}'`).join(", ") + "]";
}

// Python float formatting for messages (str(float)).
export function pyNum(n: number): string {
  if (Number.isInteger(n)) return n.toFixed(1);
  return String(n);
}

export function round(n: number, digits: number): number {
  const f = 10 ** digits;
  return Math.round((n + Number.EPSILON * Math.sign(n)) * f) / f;
}

// ------------------------------------------------------------------ validation (pydantic v2 as FastAPI reports it)

export type VError = { type: string; loc: (string | number)[]; msg: string; input: any; ctx?: Record<string, any> };

export class Invalid extends Error {
  constructor(public errors: VError[]) { super("validation"); }
}

export type Schema = (v: any, loc: (string | number)[], errs: VError[]) => any;
const MISSING = Symbol("missing");
export const UNSET = MISSING;

function err(errs: VError[], type: string, loc: (string | number)[], msg: string, input: any, ctx?: Record<string, any>) {
  const e: VError = { type, loc, msg, input };
  if (ctx) e.ctx = ctx;
  errs.push(e);
  return MISSING;
}

type StrOpts = { min?: number; max?: number; pattern?: string };
export function str(o: StrOpts = {}): Schema {
  return (v, loc, errs) => {
    if (typeof v !== "string") return err(errs, "string_type", loc, "Input should be a valid string", v);
    if (o.min !== undefined && v.length < o.min)
      return err(errs, "string_too_short", loc, `String should have at least ${o.min} character${o.min === 1 ? "" : "s"}`, v, { min_length: o.min });
    if (o.max !== undefined && v.length > o.max)
      return err(errs, "string_too_long", loc, `String should have at most ${o.max} character${o.max === 1 ? "" : "s"}`, v, { max_length: o.max });
    if (o.pattern !== undefined && !new RegExp(o.pattern).test(v))
      return err(errs, "string_pattern_mismatch", loc, `String should match pattern '${o.pattern}'`, v, { pattern: o.pattern });
    return v;
  };
}

type NumOpts = { ge?: number; gt?: number; le?: number; lt?: number };
function bounds(n: number, o: NumOpts, loc: (string | number)[], errs: VError[], v: any) {
  if (o.gt !== undefined && !(n > o.gt)) return err(errs, "greater_than", loc, `Input should be greater than ${o.gt}`, v, { gt: o.gt });
  if (o.ge !== undefined && !(n >= o.ge)) return err(errs, "greater_than_equal", loc, `Input should be greater than or equal to ${o.ge}`, v, { ge: o.ge });
  if (o.lt !== undefined && !(n < o.lt)) return err(errs, "less_than", loc, `Input should be less than ${o.lt}`, v, { lt: o.lt });
  if (o.le !== undefined && !(n <= o.le)) return err(errs, "less_than_equal", loc, `Input should be less than or equal to ${o.le}`, v, { le: o.le });
  return n;
}

export function int(o: NumOpts = {}): Schema {
  return (v, loc, errs) => {
    let n: number;
    if (typeof v === "number") {
      if (!Number.isFinite(v) || !Number.isInteger(v))
        return err(errs, "int_from_float", loc, "Input should be a valid integer, got a number with a fractional part", v);
      n = v;
    } else if (typeof v === "string" && /^\s*[+-]?\d+\s*$/.test(v)) n = parseInt(v, 10);
    else if (typeof v === "boolean") n = v ? 1 : 0;
    else if (typeof v === "string") return err(errs, "int_parsing", loc, "Input should be a valid integer, unable to parse string as an integer", v);
    else return err(errs, "int_type", loc, "Input should be a valid integer", v);
    return bounds(n, o, loc, errs, v);
  };
}

export function num(o: NumOpts = {}): Schema {
  return (v, loc, errs) => {
    let n: number;
    if (typeof v === "number" && Number.isFinite(v)) n = v;
    else if (typeof v === "string" && v.trim() !== "" && !Number.isNaN(Number(v))) n = Number(v);
    else if (typeof v === "boolean") n = v ? 1 : 0;
    else if (typeof v === "string") return err(errs, "float_parsing", loc, "Input should be a valid number, unable to parse string as a number", v);
    else return err(errs, "float_type", loc, "Input should be a valid number", v);
    return bounds(n, o, loc, errs, v);
  };
}

export function bool(): Schema {
  return (v, loc, errs) => {
    if (typeof v === "boolean") return v;
    if (v === 0 || v === 1) return v === 1;
    if (typeof v === "string") {
      const s = v.toLowerCase();
      if (["true", "1", "yes", "on", "t", "y"].includes(s)) return true;
      if (["false", "0", "no", "off", "f", "n"].includes(s)) return false;
      return err(errs, "bool_parsing", loc, "Input should be a valid boolean, unable to interpret input", v);
    }
    return err(errs, "bool_type", loc, "Input should be a valid boolean", v);
  };
}

export function any(): Schema {
  return (v) => v;
}

export function dict(value?: Schema, o: { max?: number } = {}): Schema {
  return (v, loc, errs) => {
    if (v === null || typeof v !== "object" || Array.isArray(v)) return err(errs, "dict_type", loc, "Input should be a valid dictionary", v);
    if (o.max !== undefined && Object.keys(v).length > o.max)
      return err(errs, "too_long", loc, `Dictionary should have at most ${o.max} items after validation, not ${Object.keys(v).length}`, v,
        { field_type: "Dictionary", max_length: o.max, actual_length: Object.keys(v).length });
    if (!value) return v;
    const out: Row = {};
    for (const [k, x] of Object.entries(v)) {
      const r = value(x, [...loc, k], errs);
      if (r !== MISSING) out[k] = r;
    }
    return out;
  };
}

export function list(item: Schema, o: { min?: number; max?: number } = {}): Schema {
  return (v, loc, errs) => {
    if (!Array.isArray(v)) return err(errs, "list_type", loc, "Input should be a valid list", v);
    if (o.min !== undefined && v.length < o.min)
      return err(errs, "too_short", loc, `List should have at least ${o.min} item${o.min === 1 ? "" : "s"} after validation, not ${v.length}`, v,
        { field_type: "List", min_length: o.min, actual_length: v.length });
    if (o.max !== undefined && v.length > o.max)
      return err(errs, "too_long", loc, `List should have at most ${o.max} item${o.max === 1 ? "" : "s"} after validation, not ${v.length}`, v,
        { field_type: "List", max_length: o.max, actual_length: v.length });
    const before = errs.length;
    const out = v.map((x, i) => item(x, [...loc, i], errs));
    return errs.length > before ? MISSING : out;
  };
}

// `T | None`: null passes through.
export function nullable(s: Schema): Schema {
  return (v, loc, errs) => (v === null ? null : s(v, loc, errs));
}

// A union tried in order (pydantic's smart mode is approximated: the first member that validates wins).
export function union(...ss: Schema[]): Schema {
  return (v, loc, errs) => {
    for (const s of ss) {
      const e: VError[] = [];
      const r = s(v, loc, e);
      if (!e.length) return r;
    }
    return err(errs, "union_type", loc, "Input does not match any member of the union", v);
  };
}

type Field = Schema | { s: Schema; default?: any; alias?: string; factory?: () => any };
export function obj(fields: Record<string, Field>, o: { forbid?: boolean } = {}): Schema {
  return (v, loc, errs) => {
    if (v === null || typeof v !== "object" || Array.isArray(v))
      return err(errs, "model_attributes_type", loc, "Input should be a valid dictionary or object to extract fields from", v);
    const out: Row = {};
    const before = errs.length;
    const known = new Set<string>();
    for (const [name, f] of Object.entries(fields)) {
      const spec = typeof f === "function" ? { s: f } : f;
      const key = spec.alias ?? name;
      known.add(key);
      if (!(key in v) || v[key] === undefined) {
        if ("factory" in spec && spec.factory) out[name] = spec.factory();
        else if ("default" in spec) out[name] = spec.default;
        else err(errs, "missing", [...loc, key], "Field required", v);
        continue;
      }
      const r = spec.s(v[key], [...loc, key], errs);
      if (r !== MISSING) out[name] = r;
    }
    if (o.forbid) for (const k of Object.keys(v)) if (!known.has(k)) err(errs, "extra_forbidden", [...loc, k], "Extra inputs are not permitted", v[k]);
    return errs.length > before ? MISSING : out;
  };
}

export const opt = (s: Schema, d: any = null) => ({ s: nullable(s), default: d });
export const def = (s: Schema, d: any) => ({ s, default: d });

// ------------------------------------------------------------------ request

export class Req {
  errors: VError[] = [];
  constructor(public method: string, public path: string, public query: URLSearchParams, public headers: Headers,
              public raw: Uint8Array | null, public contentType: string, public params: Record<string, string> = {},
              public form: FormData | null = null) {}

  header(name: string): string { return this.headers.get(name) ?? ""; }

  // Query parameters with FastAPI's coercion and errors (collected, raised together by `check`).
  q(name: string, s: Schema = str(), dflt: any = UNSET): any {
    const v = this.query.get(name);
    if (v === null) {
      if (dflt === UNSET) { this.errors.push({ type: "missing", loc: ["query", name], msg: "Field required", input: null }); return undefined; }
      return dflt;
    }
    const r = s(v, ["query", name], this.errors);
    return r === MISSING ? undefined : r;
  }

  qs(name: string): string[] {
    return this.query.getAll(name);
  }

  // The JSON body against a schema. `required` false: an absent body gives null.
  body(s: Schema, required = true): any {
    if (!this.raw || this.raw.length === 0) {
      if (required) this.errors.push({ type: "missing", loc: ["body"], msg: "Field required", input: null });
      return null;
    }
    let v: any;
    try { v = JSON.parse(new TextDecoder().decode(this.raw)); } catch {
      this.errors.push({ type: "json_invalid", loc: ["body", 0], msg: "JSON decode error", input: {}, ctx: { error: "Expecting value" } });
      return null;
    }
    const r = s(v, ["body"], this.errors);
    return r === MISSING ? null : r;
  }

  check(): void {
    if (this.errors.length) throw new Invalid(this.errors);
  }
}

// ------------------------------------------------------------------ routing

export type Handler = (r: Req) => Reply | Promise<Reply> | any;
type Route = { method: string; re: RegExp; keys: string[]; handler: Handler; status: number };

export class Router {
  routes: Route[] = [];

  add(method: string, pattern: string, handler: Handler, status = 200) {
    const keys: string[] = [];
    const re = new RegExp("^" + pattern.replace(/\{(\w+)(:path)?\}/g, (_, k, p) => { keys.push(k); return p ? "(.+)" : "([^/]+)"; }) + "$");
    this.routes.push({ method, re, keys, handler, status });
  }

  get(p: string, h: Handler) { this.add("GET", p, h); }
  post(p: string, h: Handler, status = 200) { this.add("POST", p, h, status); }
  put(p: string, h: Handler, status = 200) { this.add("PUT", p, h, status); }
  patch(p: string, h: Handler) { this.add("PATCH", p, h); }
  del(p: string, h: Handler, status = 200) { this.add("DELETE", p, h, status); }

  find(method: string, path: string): { route: Route; params: Record<string, string> } | "method" | null {
    let pathMatched = false;
    for (const route of this.routes) {
      const m = route.re.exec(path);
      if (!m) continue;
      pathMatched = true;
      if (route.method !== method) continue;
      const params: Record<string, string> = {};
      route.keys.forEach((k, i) => { params[k] = decodeURIComponent(m[i + 1]); });
      return { route, params };
    }
    return pathMatched ? "method" : null;
  }
}
