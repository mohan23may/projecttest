// The in-browser API's state: the console's tables and the mock systems' own memory, all in one object so the whole
// back end can be reset (or, later, saved) at once.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row, wall } from "./core";

export type Tables = {
  organisations: Row[]; services: Row[]; entitlements: Row[]; users: Row[]; groups: Row[]; group_members: Row[];
  clusters: Row[]; projects: Row[]; project_services: Row[]; project_clusters: Row[]; role_bindings: Row[]; audit_log: Row[];
  models: Row[]; model_versions: Row[]; endpoints: Row[]; endpoint_routes: Row[]; api_keys: Row[]; datasets: Row[];
  training_jobs: Row[]; project_settings: Row[]; evaluations: Row[]; endpoint_canaries: Row[];
  bare_metal_allocations: Row[]; usage_events: Row[]; price_cache: Row[]; rated_usage: Row[]; usage_sync_state: Row[];
  [name: string]: Row[];
};

export type State = {
  t: Tables;
  offset: number;                 // the dev clock: how far in the past the mock systems think it is (seconds)
  ad: Record<string, any>;        // mock systems (adapters) keyed by name
  last: Record<string, number>;   // when periodic work last ran
};

export let S: State = fresh();

export function fresh(): State {
  return { t: new Proxy({} as Tables, { get: (o, k: string) => (o[k] ??= []) }), offset: 0, ad: {}, last: {} };
}

export function setState(s: State) {
  S = s;
}

// The mock systems' clock (routers/dev.py moves it back for demos).
export const mclock = () => wall() - S.offset;

// A mock system's memory, created on first use.
export function ad<T>(name: string, init: () => T): T {
  return (S.ad[name] ??= init()) as T;
}

export const tbl = (name: string): Row[] => S.t[name];
export const find = (name: string, pred: (r: Row) => boolean): Row | undefined => tbl(name).find(pred);
export const where = (name: string, pred: (r: Row) => boolean): Row[] => tbl(name).filter(pred);
export const byId = (name: string, id: string | null | undefined): Row | undefined =>
  id == null ? undefined : tbl(name).find((r) => r.id === id);
export function insert(name: string, row: Row): Row {
  tbl(name).push(row);
  return row;
}
export function remove(name: string, pred: (r: Row) => boolean): number {
  const rows = tbl(name);
  let n = 0;
  for (let i = rows.length - 1; i >= 0; i--) if (pred(rows[i])) { rows.splice(i, 1); n++; }
  return n;
}
