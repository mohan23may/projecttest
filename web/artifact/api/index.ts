// The in-browser API: every route registered in the API's own order (app/main.py, then the product packages by name,
// then the development routes), FastAPI's error handling, a transaction per request and the reconciler's periodic
// work run lazily.
//
// Adding a route: write it in the product's module with R.get/post/put/patch/del (see core.ts for the request and
// validation helpers) and register it in the place `routers()` below says. A new product module exports
// `register(R)`, optional `init()` (usage sources, prices) and optional `reconcile()`; list it in PRODUCTS.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { HttpError, Invalid, json, Reply, Req, Router, Row, wall } from "./core";
import { S } from "./state";
import * as Core from "./routes_core";
import * as Sv from "./services";
import * as Assistant from "./assistant";
import * as BareMetal from "./baremetal";
import * as Capacity from "./capacity";
import * as Deploy from "./deploy";
import * as Fleet from "./fleet";
import * as Gateway from "./gateway";
import * as Guide from "./guide";
import * as Inference from "./inference";
import * as Optimiser from "./optimiser";
import * as Commercial from "./commercial";
import * as Providers from "./providers";
import * as Platform from "./platform";
import * as Workloads from "./workloads";

export type ApiRequest = { method: string; url: string; headers?: HeadersInit; body?: Uint8Array | null; form?: FormData | null };
type Product = { register: (R: Router) => void; init?: () => void; reconcile?: () => void };

const RECONCILE_INTERVAL = 2;   // seconds, as RECONCILE_INTERVAL in config.py
let current: { snapshot: Row | null } | null = null;

// A copy of every table, taken before a request that may write; restored if the request fails (the API's
// db.rollback()). The mock systems' own memory is not rolled back, as in the API.
function snapshot(): Row {
  const out: Row = {};
  for (const k of Object.keys(S.t)) out[k] = structuredClone(S.t[k]);
  return out;
}
function restore(snap: Row) {
  for (const k of Object.keys(S.t)) if (!(k in snap)) S.t[k].length = 0;
  for (const [k, rows] of Object.entries(snap)) { const t = S.t[k]; t.length = 0; t.push(...rows); }
}
// db.commit() part-way through a request: later failures roll back to here.
export function commit() { if (current?.snapshot) current.snapshot = snapshot(); }

const PRODUCTS: [string, Product][] = [
  ["assistant", { register: Assistant.register }],
  ["baremetal", { register: BareMetal.register, init: BareMetal.init, reconcile: BareMetal.reconcile }],
  ["capacity", { register: Capacity.register }],
  ["deploy", { register: Deploy.register, init: Deploy.init }],
  ["fleet", { register: Fleet.register }],
  ["gateway", { register: Gateway.register, reconcile: Gateway.reconcile }],
  ["guide", { register: Guide.register }],
  ["inference", { register: (R) => { Inference.registerDataplane(R); Inference.registerControl(R); Inference.registerInternal(R); }, init: Inference.init }],
  ["optimiser", { register: Optimiser.register }],
  ["platform", { register: (R) => { Platform.register(R); Platform.registerInternal(R); Commercial.register(R); Providers.register(R); }, init: () => { Platform.init(); Providers.init(); }, reconcile: Platform.reconcile }],
  ["workloads", { register: Workloads.register, init: Workloads.init, reconcile: Workloads.reconcile }],
];

function routers(): Router {
  const R = new Router();
  Core.register(R);                        // projects, internal, models, endpoints, api keys, playground, datasets, training, evaluations, usage
  BareMetal.registerCore(R, commit);       // routers/bare_metal.py
  for (const [, p] of PRODUCTS) p.register(R);
  Core.registerDev(R);
  R.get("/healthz", () => ({ status: "ok" }));
  return R;
}

let inited = false;
function init() {
  if (inited) return;
  inited = true;
  for (const [, p] of PRODUCTS) p.init?.();
}

// workers/reconciler.py run_once, at most every RECONCILE_INTERVAL seconds, before a request is handled.
export function reconcile(force = false) {
  const now = wall();
  if (!force && now - (S.last.reconcile ?? 0) < RECONCILE_INTERVAL) return;
  S.last.reconcile = now;
  try {
    for (const j of S.t.training_jobs) if (["queued", "running"].includes(j.status) || (j.status === "succeeded" && j.model_version_id == null)) Sv.trainReconcile(j);
    for (const e of S.t.evaluations) if (["queued", "running"].includes(e.status)) Sv.evalReconcile(e);
    Sv.ledgerMaybeRun(now);
    for (const [, p] of PRODUCTS) p.reconcile?.();
  } catch (e) {
    console.warn("in-browser API: reconciler pass failed", e);
  }
}

const isReply = (v: any): v is Reply => v && typeof v === "object" && typeof v.status === "number" &&
  Object.keys(v).every((k) => ["status", "body", "text", "contentType", "headers", "stream", "__reply"].includes(k));

export function createApi() {
  init();
  S.last.reconcile ??= wall();   // the worker's first pass comes one interval after start-up
  const R = routers();
  async function handle(req: ApiRequest): Promise<Reply> {
    const url = new URL(req.url, "http://api.local");
    const found = R.find(req.method.toUpperCase(), url.pathname);
    if (found === null) return json({ detail: "Not Found" }, 404);
    if (found === "method") return json({ detail: "Method Not Allowed" }, 405, { allow: "" });
    reconcile();
    const headers = new Headers(req.headers ?? {});
    const r = new Req(req.method.toUpperCase(), url.pathname, url.searchParams, headers, req.body ?? null, headers.get("content-type") ?? "",
      found.params, req.form ?? null);
    const writes = r.method !== "GET";
    const prev = current;
    current = { snapshot: writes ? snapshot() : null };
    (r as any).commit = commit;
    try {
      const out = await found.route.handler(r);
      if (isReply(out)) { const { __reply, ...rest } = out as any; void __reply; return rest; }
      if (found.route.status === 204) return { status: 204 };
      return json(out, found.route.status);
    } catch (e) {
      if (current?.snapshot) restore(current.snapshot);
      if (e instanceof HttpError) return json(e.body, e.status, e.headers);
      if (e instanceof Invalid) return json({ detail: e.errors }, 422);
      console.warn("in-browser API: unhandled error in", r.method, r.path, e);
      return { status: 500, text: "Internal Server Error", contentType: "text/plain; charset=utf-8" };
    } finally {
      current = prev;
    }
  }
  return { handle, router: R };
}
