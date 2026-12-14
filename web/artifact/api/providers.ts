// External inference clouds (api/app/products/platform/providers.py and api/app/adapters/providers.py): the operator
// connects Baseten, Fireworks AI, Together AI or any OpenAI-compatible endpoint, a second person approves each
// customer, and customers call ext/<connection>/<model>. In the browser the provider is always the mock: no network
// call, a short reply and token counts like a provider's `usage`. The provider's key is never held here either.
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { bool, def, deny, iso, list, nullable, obj, opt, pyList, Req, Router, Row, str, uuid } from "./core";
import { sha256 } from "./hash";
import * as P from "./perm";
import { byId, find, insert, mclock, tbl, where } from "./state";
import { stamp } from "./time";

export const KINDS: Record<string, { label: string; base_url: string | null }> = {
  baseten: { label: "Baseten", base_url: "https://inference.baseten.co/v1" },
  fireworks: { label: "Fireworks AI", base_url: "https://api.fireworks.ai/inference/v1" },
  together: { label: "Together AI", base_url: "https://api.together.xyz/v1" },
  openai_compatible: { label: "Other OpenAI-compatible endpoint (another cloud, or a private or VPC deployment)", base_url: null },
};
const KEY_REF = /^PROVIDER_KEY_[A-Z0-9_]{1,48}$/;
const SLUG = /^[a-z0-9][a-z0-9-]{1,30}$/;
const ALIAS = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const PREFIX = "ext/";
const METERS = ["input_tokens", "cache_read_input_tokens", "output_tokens"];
const PASSTHROUGH = ["temperature", "top_p", "seed", "stop", "presence_penalty", "frequency_penalty"];
const NOTICE = (label: string) => `Requests to these models leave the operator's GPUs: the prompt and the reply pass through ${label}, ` +
  "under that provider's terms and region. Nothing is stored by AI Cloud.";
const C = "platform_provider_connections", G = "platform_provider_grants";
const GwErr = A.GatewayError;

const valueError = (r: Req, loc: (string | number)[], input: any, msg: string) =>
  r.errors.push({ type: "value_error", loc, msg: `Value error, ${msg}`, input, ctx: { error: {} } });

const ModelIn = obj({ id: str({ min: 1, max: 200 }), alias: str() });
const ConnectionIn = obj({
  kind: str(), slug: str(), name: def(str({ max: 80 }), ""), base_url: opt(str({ max: 300 })), key_ref: str(),
  region_note: def(str({ max: 200 }), ""), models: list(ModelIn, { min: 1, max: 100 }),
});
const ConnectionPatch = obj({ enabled: opt(bool()), region_note: opt(str({ max: 200 })), models: { s: nullable(list(ModelIn, { min: 1, max: 100 })), default: null } });
const GrantIn = obj({ organisation_id: str(), note: def(str({ max: 500 }), "") });

// ModelIn's field validators, then the list's own (Python: ModelIn._id, ModelIn._alias, _check_models).
function checkModels(r: Req, models: Row[] | null): boolean {
  if (!models) return true;
  const before = r.errors.length;
  models.forEach((m, i) => {
    if (/\s/.test(m.id)) valueError(r, ["body", "models", i, "id"], m.id, "A provider model id has no spaces");
    if (!ALIAS.test(m.alias)) valueError(r, ["body", "models", i, "alias"], m.alias, "alias: lower-case letters, digits, dot, dash or underscore, up to 64");
  });
  if (r.errors.length > before) return false;
  if (new Set(models.map((m) => m.alias)).size !== models.length) { valueError(r, ["body", "models"], models, "Each alias is used once"); return false; }
  return true;
}

function actor(r: Req): string {
  P.operator(r);
  const name = [...r.header("x-operator-name").trim().toLowerCase()].filter((ch) => /[a-z0-9.\-_@]/.test(ch)).join("").slice(0, 60);
  return name ? `dev-operator:${name}` : "dev-operator";
}

const baseUrl = (c: Row) => (KINDS[c.kind].base_url ?? c.base_url).replace(/\/+$/, "");
const connDict = (c: Row) => ({ id: c.id, slug: c.slug, kind: c.kind, name: c.name, base_url: c.base_url, key_ref: c.key_ref, models: c.models, enabled: !!c.enabled });
function connOut(c: Row, grants?: Row[]): Row {
  const out: Row = { ...connDict(c), label: KINDS[c.kind].label, effective_base_url: baseUrl(c), region_note: c.region_note, key_present: false,
    created_by: c.created_by, created_at: iso(c.created_at), callable_models: c.models.map((m: Row) => `${PREFIX}${c.slug}/${m.alias}`) };
  if (grants !== undefined) out.grants = grants;
  return out;
}
const grantOut = (g: Row, orgName: string) => ({ id: g.id, organisation_id: g.organisation_id, organisation_name: orgName, connection_id: g.connection_id,
  status: g.status, requested_by: g.requested_by, requested_at: iso(g.requested_at), approved_by: g.approved_by,
  approved_at: g.approved_at ? iso(g.approved_at) : null, note: g.note });

function conn404(id: string): Row {
  const c = byId(C, id);
  if (!c) deny("not_found", "Connection not found", 404);
  return c!;
}
function grant404(id: string): Row {
  const g = byId(G, id);
  if (!g) deny("not_found", "Grant not found", 404);
  return g!;
}
const orgName = (id: string) => byId("organisations", id)?.name ?? "";

function approvedConns(orgId: string): Row[] {
  const ids = new Set(where(G, (g) => g.organisation_id === orgId && g.status === "approved").map((g) => g.connection_id));
  return tbl(C).filter((c) => ids.has(c.id)).sort((a, b) => (a.slug < b.slug ? -1 : a.slug > b.slug ? 1 : 0));
}

export function modelsFor(orgId: string): Row[] {
  return approvedConns(orgId).flatMap((c) => c.models.map((m: Row) => ({ model: `${PREFIX}${c.slug}/${m.alias}`, provider: KINDS[c.kind].label,
    connection: c.name, enabled: !!c.enabled, region_note: c.region_note })));
}

export const isExternal = (model: string) => model.startsWith(PREFIX);

function resolve(orgId: string, model: string): [Row, string] {
  const rest = model.slice(PREFIX.length);
  const i = rest.indexOf("/");
  const slug = i < 0 ? rest : rest.slice(0, i), alias = i < 0 ? "" : rest.slice(i + 1);
  const c = find(C, (x) => x.slug === slug);
  const m = c ? c.models.find((x: Row) => x.alias === alias) : undefined;
  if (!m) throw new GwErr(404, "model_not_found", `The model ${model} does not exist`);
  const g = find(G, (x) => x.organisation_id === orgId && x.connection_id === c!.id);
  if (!g || g.status !== "approved")
    throw new GwErr(403, "provider_not_approved", `Your organisation is not approved to call ${KINDS[c!.kind].label}; ask your account team`);
  if (!c!.enabled) throw new GwErr(503, "model_unavailable", `The connection ${slug} is switched off`);
  return [connDict(c!), m.id];
}

function requestBody(model: string, req: Row): Row {
  const body: Row = { model, messages: req.messages.map((m: Row) => ({ role: m.role, content: m.content || "" })), max_tokens: req.max_tokens, stream: false };
  if (req.tools) body.tools = req.tools.map((t: Row) => ({ type: "function", function: { name: t.name, description: t.description ?? "", parameters: t.parameters } }));
  if (req.response_schema !== null) body.response_format = { type: "json_schema" };
  else if (req.json_mode) body.response_format = { type: "json_object" };
  for (const k of PASSTHROUGH) if (req.sampling[k] != null) body[k] = req.sampling[k];
  return body;
}

// MockProviders.chat and parse_reply, as one step.
function mockChat(conn: Row, model: string, body: Row): Row {
  const words = body.messages.reduce((s: number, m: Row) => s + String(m.content ?? "").split(/\s+/).filter(Boolean).length, 0);
  const text = body.response_format ? "{}" : `Reply from ${KINDS[conn.kind].label} (${model}).`;
  const out = Math.min(body.max_tokens || 256, 8 + (words * 7) % 24);
  return { text, tool_calls: null, finish_reason: "stop", input_tokens: 12 + 2 * words, cache_read_input_tokens: 0, output_tokens: out };
}

export function infer(c: { key: Row; organisation_id: string; project_id: string }, req: Row): Row {
  if (req.kind !== "chat") throw new GwErr(400, "unsupported_parameter", "External models are offered for chat requests only");
  if (req.service_tier !== "standard") throw new GwErr(400, "invalid_service_tier", "External models are served at the provider's standard tier");
  if ((req.sampling.n || 1) !== 1 || req.sampling.logprobs) throw new GwErr(400, "unsupported_parameter", "External models take n=1 and no logprobs");
  if (req.messages.some((m: Row) => m.images && m.images.length)) throw new GwErr(400, "unsupported_parameter", "Images are not sent to external models");
  const [conn, providerModel] = resolve(c.organisation_id, req.model);
  const reply = mockChat(conn, providerModel, requestBody(providerModel, req));
  const ts = mclock();
  const usage = tbl("provider_usage");
  insert("provider_usage", { ts, organisation_id: c.organisation_id, project_id: c.project_id, key_id: c.key.external_id, connection_id: conn.id,
    kind: conn.kind, model: req.model, input_tokens: reply.input_tokens, cache_read_input_tokens: reply.cache_read_input_tokens, output_tokens: reply.output_tokens });
  return { id: `ext${String(usage.length).padStart(10, "0")}`, created: Math.trunc(ts), model: req.model, served_model: providerModel, kind: "chat",
    tool_parser: "hermes", reasoning_parser: null, service_tier: "standard", pool: "external", resource_id: conn.id, route: null, embeddings: null,
    scores: null, reasoning: null, logprobs: null, provider: KINDS[conn.kind].label, ...reply };
}

const pyF = (n: number) => (Number.isInteger(n) ? `${n}.0` : String(n));
export function tokenSource(orgId: string, start: number, end: number): A.UsageLine[] {
  const sums = new Map<string, number>();
  for (const r of tbl("provider_usage")) {
    if (r.organisation_id !== orgId || !(start <= r.ts && r.ts < end)) continue;
    const day = Math.floor(r.ts / A.DAY) * A.DAY;
    for (const m of METERS) if (r[m]) {
      const k = JSON.stringify([r.project_id, r.connection_id, r.kind, day, m]);
      sums.set(k, (sums.get(k) ?? 0) + r[m]);
    }
  }
  return [...sums.keys()].sort().map((k) => {
    const [project, conn, kind, day, meter] = JSON.parse(k);
    const sku = `external.${kind}.${meter}`;
    const l = A.usageLine(orgId, project, "external_inference", conn, meter, sums.get(k)!, "tokens", sku, Math.max(day, start), Math.min(day + A.DAY, end));
    l.event_id = "ue_" + sha256(["external", orgId, project, conn, sku, pyF(day)].join("|")).slice(0, 32);
    return l;
  });
}

function badUrl(v: string | null): boolean {
  try {
    const u = new URL(v ?? "");
    return u.protocol !== "https:" || !u.hostname || !!u.username || !!u.password || !!u.search || !!u.hash;
  } catch { return true; }
}

export function register(R: Router) {
  const I = "/v1/internal/providers";
  R.get(I, (r) => {
    P.operator(r);
    const grants: Record<string, Row[]> = {};
    for (const g of [...tbl(G)].sort((a, b) => a.requested_at - b.requested_at)) (grants[g.connection_id] ??= []).push(grantOut(g, orgName(g.organisation_id)));
    const conns = [...tbl(C)].sort((a, b) => (a.slug < b.slug ? -1 : a.slug > b.slug ? 1 : 0));
    return { kinds: Object.entries(KINDS).map(([key, v]) => ({ key, label: v.label, base_url: v.base_url })), adapter: "mock",
      items: conns.map((c) => connOut(c, grants[c.id] ?? [])) };
  });
  R.post(I, (r) => {
    const who = actor(r);
    const body = r.body(ConnectionIn);
    if (body) {
      let ok = true;
      if (!(body.kind in KINDS)) { valueError(r, ["body", "kind"], body.kind, `kind must be one of ${pyList(Object.keys(KINDS))}`); ok = false; }
      if (!SLUG.test(body.slug)) { valueError(r, ["body", "slug"], body.slug, "slug: 2 to 31 lower-case letters, digits or dashes"); ok = false; }
      if (!KEY_REF.test(body.key_ref)) { valueError(r, ["body", "key_ref"], body.key_ref,
        "key_ref names an environment variable PROVIDER_KEY_<NAME> (capitals, digits, _); it holds the key, which is never sent here"); ok = false; }
      if (!checkModels(r, body.models)) ok = false;
      if (ok) {
        const raw = JSON.parse(new TextDecoder().decode(r.raw!));   // pydantic's model validator reports the input as sent
        if (body.kind === "openai_compatible") { if (badUrl(body.base_url))
          valueError(r, ["body"], raw, "base_url: an https URL with no credentials, query or fragment, e.g. https://host/v1"); }
        else if (body.base_url) valueError(r, ["body"], raw, `${body.kind} has a fixed base URL; leave base_url out`);
      }
    }
    r.check();
    if (find(C, (c) => c.slug === body.slug)) deny("conflict", `A connection named ${body.slug} exists`, 409);
    const c = insert(C, { id: uuid(), slug: body.slug, kind: body.kind, name: body.name || KINDS[body.kind].label, base_url: body.base_url,
      key_ref: body.key_ref, region_note: body.region_note, models: body.models.map((m: Row) => ({ id: m.id, alias: m.alias })), enabled: true,
      created_by: who, created_at: stamp() });
    return connOut(c, []);
  }, 201);
  R.patch(`${I}/{conn_id}`, (r) => {
    actor(r);
    const body = r.body(ConnectionPatch);
    if (body) checkModels(r, body.models);
    r.check();
    const c = conn404(r.params.conn_id);
    if (body.enabled !== null) c.enabled = body.enabled;
    if (body.region_note !== null) c.region_note = body.region_note;
    if (body.models !== null) c.models = body.models.map((m: Row) => ({ id: m.id, alias: m.alias }));
    return connOut(c);
  });
  R.post(`${I}/{conn_id}/check`, (r) => {
    P.operator(r);
    const c = conn404(r.params.conn_id);
    const listed = new Set(c.models.map((m: Row) => m.id));
    return { ok: true, status: 200, models_listed: c.models.map((m: Row) => m.id), message: "Mock provider: no network call",
      models: c.models.map((m: Row) => ({ ...m, listed_by_provider: listed.size ? listed.has(m.id) : null })) };
  });
  R.post(`${I}/{conn_id}/grants`, (r) => {
    const who = actor(r);
    const body = r.body(GrantIn); r.check();
    const c = conn404(r.params.conn_id);
    const org = byId("organisations", body.organisation_id);
    if (!org) deny("not_found", "Organisation not found", 404);
    let g = find(G, (x) => x.organisation_id === org!.id && x.connection_id === c.id);
    if (g && ["pending", "approved"].includes(g.status)) deny("conflict", `${org!.name} already has a ${g.status} grant for ${c.slug}`, 409);
    if (!g) g = insert(G, { id: uuid(), organisation_id: org!.id, connection_id: c.id });
    Object.assign(g, { status: "pending", requested_by: who, requested_at: stamp(), approved_by: null, approved_at: null, note: body.note });
    P.auditAs(org!.id, who, "provider_grant.requested", `provider_grant/${g.id}`, { connection: c.slug });
    return grantOut(g, org!.name);
  }, 201);
  R.post(`${I}/grants/{grant_id}/approve`, (r) => {
    const who = actor(r);
    const g = grant404(r.params.grant_id);
    if (g.status !== "pending") deny("conflict", "Nothing is waiting for approval", 409);
    if (g.requested_by === who) deny("same_person", "A different person must approve the access they did not request", 409);
    Object.assign(g, { status: "approved", approved_by: who, approved_at: stamp() });
    P.auditAs(g.organisation_id, who, "provider_grant.approved", `provider_grant/${g.id}`, { connection_id: g.connection_id });
    return grantOut(g, orgName(g.organisation_id));
  });
  R.post(`${I}/grants/{grant_id}/revoke`, (r) => {
    const who = actor(r);
    const g = grant404(r.params.grant_id);
    if (g.status === "revoked") deny("conflict", "Already revoked", 409);
    g.status = "revoked";
    P.auditAs(g.organisation_id, who, "provider_grant.revoked", `provider_grant/${g.id}`, { connection_id: g.connection_id });
    return grantOut(g, orgName(g.organisation_id));
  });
  R.get("/v1/providers/models", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"); r.check();
    const project = P.getProject(user, projectId);
    const items = modelsFor(project.organisation_id);
    const labels = [...new Set(items.map((i) => i.provider))].sort();
    return { items, notice: labels.length ? NOTICE(labels.join(", ")) : null };
  });
}

export function init() {
  A.TOKEN_SOURCES.push(tokenSource);
}
