// products/gateway/analytics.py: gateway traffic per day, model, key and service tier (requests, tokens, latency, cache
// hits and refusals), from what the gateway records per request: counts and timings only, never a prompt or an output.
// Also the window and key-name helpers of products/gateway/routes.py that the deployment metrics share.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { round, Row } from "./core";
import { dp } from "./inference";
import { mclock, where } from "./state";

function pct(values: number[], p: number): number | null {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.max(0, Math.ceil(p * s.length) - 1))];
}

type Bucket = { requests: number; errors: number; input_tokens: number; cached_tokens: number; output_tokens: number; _lat: number[]; _ttft: number[] };
const bucket = (): Bucket => ({ requests: 0, errors: 0, input_tokens: 0, cached_tokens: 0, output_tokens: 0, _lat: [], _ttft: [] });

function close(b: Bucket): Row {
  const prompt = b.input_tokens + b.cached_tokens;
  return { requests: b.requests, errors: b.errors, input_tokens: b.input_tokens, cached_tokens: b.cached_tokens, output_tokens: b.output_tokens,
    p50_latency_ms: pct(b._lat, 0.5), p95_latency_ms: pct(b._lat, 0.95), p50_ttft_ms: pct(b._ttft, 0.5),
    cache_hit_rate: prompt ? round(b.cached_tokens / prompt, 4) : 0.0,
    error_rate: b.requests + b.errors ? round(b.errors / (b.requests + b.errors), 4) : 0.0 };
}

const dayOf = (ts: number) => new Date(ts * 1000).toISOString().slice(0, 10);
function at(m: Map<string, Bucket>, k: string): Bucket {
  let b = m.get(k);
  if (!b) m.set(k, b = bucket());
  return b;
}
const byKey = (a: [string, unknown], b: [string, unknown]) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);

export function summarise(records: Row[], refusals: Row[], keyNames: Record<string, string>, resource: string | null = null): Row {
  const totals = bucket(), days = new Map<string, Bucket>(), model = new Map<string, Bucket>(), keyb = new Map<string, Bucket>(),
    tier = new Map<string, Bucket>();
  const codes = new Map<string, number>();
  for (const r of records) {
    if (resource && r.resource_id !== resource) continue;
    for (const b of [totals, at(days, dayOf(r.ts)), at(model, r.model ?? ""), at(keyb, r.key_id ?? ""), at(tier, r.service_tier ?? "standard")]) {
      b.requests += 1;
      b.input_tokens += r.input_tokens ?? 0;
      b.cached_tokens += r.cache_read_input_tokens ?? 0;
      b.output_tokens += r.output_tokens ?? 0;
      if (r.latency_ms != null) { b._lat.push(r.latency_ms); b._ttft.push(r.ttft_ms); }
    }
  }
  if (resource === null) {
    for (const e of refusals) {
      for (const b of [totals, at(days, dayOf(e.ts)), at(model, e.model ?? ""), at(keyb, e.key_id ?? "")]) b.errors += 1;
      codes.set(e.code, (codes.get(e.code) ?? 0) + 1);
    }
  }
  return {
    totals: close(totals),
    by_day: [...days.entries()].sort(byKey).map(([d, b]) => ({ day: d, ...close(b) })),
    by_model: [...model.entries()].map(([m, b]): Row => ({ model: m, ...close(b) })).sort((a, b) => b.requests - a.requests),
    by_key: [...keyb.entries()].map(([k, b]): Row => ({ key_id: k, key: keyNames[k] ?? "unknown key", ...close(b) }))
      .sort((a, b) => b.requests - a.requests),
    by_tier: [...tier.entries()].sort(byKey).map(([t, b]) => ({ tier: t, ...close(b) })),
    errors_by_code: [...codes.entries()].map(([code, count]) => ({ code, count })).sort((a, b) => b.count - a.count),
  };
}

// The project's records and refusals in the last `days` days, by the gateway's clock.
export function records(project: Row, days: number, organisationId: string): [Row[], Row[]] {
  const g = dp();
  const nowTs = mclock();
  const start = nowTs - days * 86400, end = nowTs + 1;
  const pick = (xs: Row[]) => xs.filter((r) => r.organisation_id === organisationId && r.project_id === project.id && start <= r.ts && r.ts < end);
  return [pick(g.token_records ?? []), pick(g.refusals ?? [])];
}

export function keyNames(project: Row): Record<string, string> {
  const out: Record<string, string> = {};
  for (const k of where("api_keys", (k) => k.organisation_id === project.organisation_id && k.project_id === project.id)) out[k.external_id] = k.name;
  return out;
}
