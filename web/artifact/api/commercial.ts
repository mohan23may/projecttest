// Commercial profiles (api/app/products/platform/commercial.py): each customer's offer, the usage tiers its keys may
// call and its monthly token commitment. One person proposes, a different person approves; the data plane enforces
// only the approved profile. Prices are not held here. Usage is month to date from the metering mock.
import * as A from "./adapters";
import { def, deny, int, iso, list, obj, Req, Router, Row, str } from "./core";
import * as P from "./perm";
import { byId, insert, tbl } from "./state";
import { stamp } from "./time";

export const TIERS = ["batch", "background", "standard", "priority"];
export const OFFERS: Record<string, string> = {
  self_serve: "Self-serve: pay as you go on shared capacity",
  growth: "Growth: committed monthly tokens, shared capacity",
  enterprise: "Enterprise: commitment, priority and reserved throughput",
  sovereign: "Sovereign: enterprise terms in a sovereign region",
};
const METERS = ["input_tokens", "cache_read_input_tokens", "output_tokens"];
const T = "platform_commercial_profiles";

const pyList = (xs: string[]) => "[" + xs.map((x) => `'${x}'`).join(", ") + "]";
const valueError = (r: Req, loc: (string | number)[], input: any, msg: string) =>
  r.errors.push({ type: "value_error", loc, msg: `Value error, ${msg}`, input, ctx: { error: {} } });

const ProfileIn = obj({
  offer: str(),
  allowed_tiers: list(str(), { min: 1 }),
  monthly_token_commit_millions: def(int({ ge: 0, le: 10_000_000 }), 0),
  billing_plan_ref: def(str({ max: 120 }), ""),
  note: def(str({ max: 500 }), ""),
});
const DecisionIn = obj({ note: def(str({ max: 500 }), "") });

// The operator's name: X-Operator-Name, normalised as the API does in mock mode.
function actor(r: Req): string {
  P.operator(r);
  const name = [...r.header("x-operator-name").trim().toLowerCase()].filter((ch) => /[a-z0-9.\-_@]/.test(ch)).join("").slice(0, 60);
  return name ? `dev-operator:${name}` : "dev-operator";
}

const profile = (orgId: string): Row | undefined => tbl(T).find((p) => p.organisation_id === orgId);

export function approvedTiers(orgId: string): string[] | null {
  const p = profile(orgId);
  return p && p.approved ? [...p.approved.allowed_tiers] : null;
}

function out(org: Row, p: Row | undefined, usage?: Row): Row {
  const status = !p ? "not_set" : p.pending ? "pending_approval" : p.approved ? "approved" : "not_set";
  return {
    organisation_id: org.id, organisation_name: org.name, billing_mode: org.billing_mode, status, version: p ? p.version : 0,
    approved: p ? p.approved : null, approved_by: p ? p.approved_by : null, approved_at: p && p.approved_at ? iso(p.approved_at) : null,
    pending: p ? p.pending : null, requested_by: p ? p.requested_by : null, requested_at: p && p.requested_at ? iso(p.requested_at) : null,
    history: p ? (p.history ?? []).slice(-10) : [], ...(usage !== undefined ? { usage } : {}),
  };
}

function usage(orgId: string): Row {
  const end = stamp();
  const d = new Date(end * 1000);
  const start = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1) / 1000;
  let report;
  try { report = A.tokenUsage(orgId, start, end + 1); } catch { return { available: false }; }
  const totals: Record<string, number> = Object.fromEntries(METERS.map((m) => [m, 0]));
  for (const line of report.lines) if (line.meter in totals) totals[line.meter] += line.quantity;
  const ints = Object.fromEntries(METERS.map((m) => [m, Math.trunc(totals[m])]));
  return { available: true, month_start: iso(start), as_of: iso(report.as_of), ...ints,
    total_tokens: Math.trunc(METERS.reduce((s, m) => s + totals[m], 0)) };
}

function org404(id: string): Row {
  const o = byId("organisations", id);
  if (!o) deny("not_found", "Organisation not found", 404);
  return o;
}

export function register(R: Router) {
  const I = "/v1/internal/commercial";
  R.get(`${I}/accounts`, (r) => {
    P.operator(r);
    const orgs = [...tbl("organisations")].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    return { offers: Object.entries(OFFERS).map(([key, label]) => ({ key, label })), tiers: TIERS,
      items: orgs.map((o) => out(o, profile(o.id), usage(o.id))) };
  });
  R.get(`${I}/accounts/{org_id}`, (r) => {
    P.operator(r);
    const org = org404(r.params.org_id);
    return out(org, profile(org.id), usage(org.id));
  });
  R.put(`${I}/accounts/{org_id}`, (r) => {
    const who = actor(r);
    const body = r.body(ProfileIn);
    if (body) {
      if (!(body.offer in OFFERS)) valueError(r, ["body", "offer"], body.offer, `offer must be one of ${pyList(Object.keys(OFFERS))}`);
      const bad = body.allowed_tiers.filter((t: string) => !TIERS.includes(t));
      if (bad.length) valueError(r, ["body", "allowed_tiers"], body.allowed_tiers, `Unknown tiers ${pyList(bad)}; use ${pyList(TIERS)}`);
      else if (!body.allowed_tiers.includes("standard")) valueError(r, ["body", "allowed_tiers"], body.allowed_tiers, "Every profile includes the standard tier");
      else body.allowed_tiers = TIERS.filter((t) => body.allowed_tiers.includes(t));
    }
    r.check();
    const org = org404(r.params.org_id);
    let p = profile(org.id);
    if (!p) p = insert(T, { organisation_id: org.id, pending: null, requested_by: null, requested_at: null, approved: null,
      approved_by: null, approved_at: null, version: 0, history: [] });
    const pending = { offer: body.offer, allowed_tiers: body.allowed_tiers, monthly_token_commit_millions: body.monthly_token_commit_millions,
      billing_plan_ref: body.billing_plan_ref, note: body.note };
    p.pending = pending; p.requested_by = who; p.requested_at = stamp();
    p.history = [...(p.history ?? []), { at: iso(p.requested_at), by: who, action: "proposed", profile: pending }];
    P.auditAs(org.id, who, "commercial_profile.proposed", `commercial_profile/${org.id}`, { offer: body.offer, allowed_tiers: body.allowed_tiers });
    return out(org, p);
  });
  R.post(`${I}/accounts/{org_id}/approve`, (r) => {
    const who = actor(r);
    const body = r.body(DecisionIn, false); r.check();
    const org = org404(r.params.org_id);
    const p = profile(org.id);
    if (!p || !p.pending) deny("conflict", "Nothing is waiting for approval", 409);
    if (p!.requested_by === who) deny("same_person", "A different person must approve the change they did not propose", 409);
    p!.approved = p!.pending; p!.approved_by = who; p!.approved_at = stamp();
    p!.pending = null; p!.version += 1;
    p!.history = [...(p!.history ?? []), { at: iso(p!.approved_at), by: who, action: "approved", version: p!.version, note: body ? body.note : "" }];
    P.auditAs(org.id, who, "commercial_profile.approved", `commercial_profile/${org.id}`, { version: p!.version, allowed_tiers: p!.approved.allowed_tiers });
    return out(org, p);
  });
  R.post(`${I}/accounts/{org_id}/reject`, (r) => {
    const who = actor(r);
    const body = r.body(DecisionIn, false); r.check();
    const org = org404(r.params.org_id);
    const p = profile(org.id);
    if (!p || !p.pending) deny("conflict", "Nothing is waiting for approval", 409);
    p!.pending = null;
    p!.history = [...(p!.history ?? []), { at: iso(stamp()), by: who, action: "rejected", note: body ? body.note : "" }];
    P.auditAs(org.id, who, "commercial_profile.rejected", `commercial_profile/${org.id}`, {});
    return out(org, p);
  });
  R.get("/v1/commercial/profile", (r) => {
    const user = P.currentUser(r);
    const projectId = r.q("project_id"); r.check();
    const project = P.getProject(user, projectId);
    const p = profile(project.organisation_id);
    const a = p ? p.approved : null;
    return { status: a ? "approved" : "not_set", version: p ? p.version : 0, offer: a ? a.offer : null,
      offer_label: a ? OFFERS[a.offer] ?? null : null, allowed_tiers: a ? a.allowed_tiers : TIERS,
      monthly_token_commit_millions: a ? a.monthly_token_commit_millions : 0, change_pending: !!(p && p.pending) };
  });
}
