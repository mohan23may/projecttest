// Shapes of the fleet routes (docs/FLEET.md): customer GPU utilisation and token economics, the operator fleet views
// and DCIM. Money fields are decimal strings, as the API returns them.
export type Recommendation = { code: string; severity: "critical" | "warning" | "info"; message: string;
  link: { kind: string; path: string } | null; serverless_cost?: string; dedicated_cost?: string };

export type UtilResource = { kind: string; id: string; name: string; project_id: string | null; gpu_type: string; region: string; gpus: number;
  live: boolean; gpu_hours_allocated: number; gpu_hours_busy: number; utilisation_pct: number; sm_active_pct: number; gpu_util_pct: number;
  tensor_active_pct: number; memory_used_pct: number; power_w_avg: number | null; temp_c_max: number | null; xid_errors: number;
  telemetry_coverage_pct: number; cost: string; idle_cost: string; cost_basis: string; href_kind: string;
  runs_on: { kind: string; id: string } | null; in_totals: boolean; recommendation: Recommendation | null };

export type Utilisation = { organisation_id: string; project_id: string | null; days: number; window: { start: string; end: string }; currency: string;
  totals: { gpus_allocated: number; gpu_hours_allocated: number; gpu_hours_busy: number; utilisation_pct: number; sm_active_pct: number;
    gpu_util_pct: number; memory_used_pct: number; power_kwh: number; cost: string; idle_cost: string };
  by_day: { date: string; gpu_hours_allocated: number; gpu_hours_busy: number; utilisation_pct: number }[];
  resources: UtilResource[];
  thresholds: { low_utilisation_pct: number; release_utilisation_pct: number; high_utilisation_pct: number; memory_high_pct: number; sustained_hours: number } };

export type GpuNow = { index: number; uuid: string; host: string; util_pct: number; sm_active_pct: number; tensor_active_pct: number;
  mem_used_gb: number; mem_total_gb: number; power_w: number; temp_c: number; xid_errors: number };
export type HourPoint = { ts: string; util_pct: number; sm_active_pct: number; tensor_active_pct: number; memory_used_pct: number; power_w: number;
  temp_c: number; xid_errors: number };
export type ResourceDetail = { resource: UtilResource; days: number; window: { start: string; end: string };
  hosts: { host: string; gpu_indices: number[] }[]; gpus: GpuNow[]; series: HourPoint[] };

export type TokenRow = { name: string; kind: string; gpu_type: string | null; gpus: number | null; gpu_hours: number | null; requests: number;
  input_tokens: number; cached_tokens: number; output_tokens: number; tokens_per_gpu_hour: number | null; output_tokens_per_sec_per_gpu: number | null;
  cost: string; cost_per_million_tokens: string | null; serverless_cost_same_tokens: string | null; cheaper: "dedicated" | "serverless" | null; comparable?: boolean; min_output_tokens?: number;
  id: string; href_kind: string; model: string | null; serverless_model: string | null };
export type Tokens = { project_id: string; days: number; currency: string; items: TokenRow[] };

export type FleetUtilisation = { days: number; window: { start: string; end: string }; filters: { region: string | null; gpu_type: string | null };
  gpus_total: number; gpus_allocated: number; gpus_busy_equiv: number; allocation_pct: number; utilisation_pct: number; effective_pct: number;
  gpu_hours_allocated: number; gpu_hours_busy: number;
  by_pool: { region: string; gpu_type: string; pool: string; gpus_total: number; gpus_allocated: number; gpus_busy_equiv: number; allocation_pct: number;
    utilisation_pct: number; effective_pct: number }[];
  by_product: { product: string; gpus: number; gpu_hours_allocated: number; gpu_hours_busy: number; utilisation_pct: number; share_of_fleet_pct: number }[];
  by_tenant: { organisation_id: string | null; organisation: string; gpus: number; gpu_hours_allocated: number; gpu_hours_busy: number; utilisation_pct: number }[];
  by_day: { date: string; gpus_allocated: number; gpu_hours_allocated: number; gpu_hours_busy: number; allocation_pct: number; utilisation_pct: number }[];
  targets: { allocation_pct: number; utilisation_pct: number } };

export type EconomicsRow = { region?: string; model?: string; gpu_type: string; product: string; resources: number; gpu_hours_available: number;
  gpu_hours_serving: number; utilisation_pct: number; input_tokens: number; cached_tokens: number; output_tokens: number; tokens: number;
  tokens_per_gpu_hour: number | null; tokens_per_sec_per_gpu: number | null; token_revenue: string; revenue_basis: string;
  revenue_per_gpu_hour: number | null; rental_price_per_gpu_hour: number; rental_price_sku: string; decision: "serve_tokens" | "rent_gpus" | null;
  gpu_cost_per_hour: number | null; cost_per_million_tokens: Record<string, number> | null; throughput_basis: string };
export type TokenEconomics = { days: number; week: string; window: { start: string; end: string }; currency: string; pools: EconomicsRow[];
  models: EconomicsRow[]; scenarios: { tokens_per_second: number; price_per_million_tokens: number;
    cases: { case: string; utilisation: number; throughput: number; tokens_per_gpu_hour: number; revenue_per_gpu_hour: number }[] };
  assumptions: { p2_utilisation: number[]; gpu_cost_per_hour: Record<string, number>; target_utilisation_pct: number } };

export type SyncRun = { id: string; adapter: string; at: string; summary: Record<string, { added: number; removed: number; changed: number; total: number }>;
  changes: { kind: string; id: string; name: string | null; change: string }[] | null; unplaced_hosts: { host_id: string; name: string; serial: string }[] };
export type Site = { id: string; name: string; slug: string; status: string; region: string; region_name: string | null; country: string | null;
  sovereign: boolean; region_status: string | null; rooms: { name: string; racks: number }[]; racks: number; servers: number; gpus: number;
  power_capacity_kw: number; it_power_kw: number; facility_power_kw: number; pue: number | null; alerts: { critical: number; warning: number } };
export type Sites = { items: Site[]; adapter: string; last_sync: SyncRun | null };
export type Rack = { id: string; name: string; site_id: string; site: string | null; room: string; row: string; u_height: number; status: string;
  cooling: string; power_capacity_kw: number; power_draw_kw: number; power_utilisation_pct: number | null; committed_kw: number; cooling_kw: number;
  inlet_c: number; outlet_c: number; u_used: number; u_free: number; gpus: number; gpu_temp_max_c: number | null; servers: number };
export type Feed = { id: string; name: string; leg: string; panel: string; voltage: number; amperage: number; phase: string; max_utilization: number;
  available_kw: number; load_kw: number; utilisation_pct: number | null; phase_currents_a: number[]; phase_imbalance_pct: number };
export type Device = { id: string; name: string; role: string; position: number | null; top_u: number | null; u_height: number; face: string; serial: string;
  gpu_type: string | null; gpu_count: number; max_draw_w: number; host_id: string | null; lifecycle_state: string | null; power_state: string | null;
  allocation_id: string | null; tenant: { organisation_id: string | null; organisation: string | null } | null;
  tenants: { organisation_id: string | null; organisation: string | null }[]; gpus_allocated: number | null; power_w: number;
  gpu_temp_max_c: number | null; sm_active_pct: number | null; xid_errors: number; health: "ok" | "warning" | "critical"; health_reasons: string[] };
export type DcimAlert = { id: string; code: string; severity: "critical" | "warning"; message: string; site_id: string; site: string | null; rack_id: string;
  rack: string; device_id: string | null; device: string | null; host_id: string | null; value: unknown; threshold: unknown };
export type RackDetail = { rack: Rack; feeds: Feed[]; devices: Device[]; units: { u: number; device_id: string | null }[]; alerts: DcimAlert[] };
export type Alerts = { items: DcimAlert[]; counts: { critical: number; warning: number }; thresholds: Record<string, unknown>; at: string };
export type CapacityRack = { rack_id: string; rack: string; room: string; row: string; cooling: string; status: string; power_capacity_kw: number;
  committed_kw: number; power_free_kw: number; cooling_free_kw: number; u_free_runs: number[]; fits_by_power: number; fits_by_cooling: number;
  fits_by_space: number; fits: number; binding_constraint: string };
export type Capacity = { gpu_type: string; server: { model: string; max_power_kw: number; u_height: number; gpus: number }; servers_fit: number;
  sites: { site_id: string; site: string; region: string; servers_fit: number; gpus_fit: number; binding_constraints: Record<string, number>;
    committed: { pool_gpus: number; reserved_gpus: number; in_use_gpus: number; held_gpus: number; headroom_gpus: number; servers_needed_for_reservations: number };
    bare_metal: { hosts: number; allocated: number; tenant_ready: number; failed: number }; racks: CapacityRack[] }[] };

export const KIND_LABEL: Record<string, string> = { bare_metal: "Bare metal", instance: "GPU instance", cluster: "Kubernetes cluster",
  deployment: "Deployment", slurm: "Slurm cluster", job: "Job", workspace: "Workspace", serverless: "Serverless" };
export const PRODUCT_LABEL: Record<string, string> = { bare_metal: "Bare metal", kubernetes: "Kubernetes", instances: "GPU instances",
  dedicated: "Dedicated endpoints", shared: "Shared fleet", serverless: "Serverless pools", slurm: "Slurm", jobs: "Jobs", workspaces: "Workspaces",
  unallocated: "Unallocated" };
export const REC_LABEL: Record<string, string> = { health_check: "Health check", larger_gpu: "Larger GPU", scale_out: "Scale out",
  move_to_serverless: "Move to serverless", scale_to_zero: "Scale to zero", release: "Release", rightsize: "Rightsize" };

export const pct = (v: number | null | undefined, digits = 1) => (v === null || v === undefined ? "–" : `${v.toFixed(digits)}%`);
// Amounts are USD (the screens say so in a label); "$" keeps tiles and table cells narrow. `whole` drops the cents.
export const usd = (v: string | number | null | undefined, whole = false) => {
  if (v === null || v === undefined) return "–";
  const n = typeof v === "string" ? Number(v) : v;
  const digits = whole && Math.abs(n) >= 100 ? 0 : 2;
  return new Intl.NumberFormat("en-AU", { style: "currency", currency: "USD", currencyDisplay: "narrowSymbol", minimumFractionDigits: digits,
    maximumFractionDigits: n !== 0 && Math.abs(n) < 0.01 ? 6 : digits }).format(n);
};

// The console page an API link of a recommendation points to.
export function recommendationHref(projectId: string, r: Recommendation): string | null {
  if (!r.link) return null;
  if (r.link.kind === "break_fix") return `/p/${projectId}/bare-metal`;
  if (r.link.kind === "serverless_model") return `/p/${projectId}/model-catalogue`;
  if (r.link.kind === "deployment") return `/p/${projectId}/deployments/${r.link.path.split("/").pop()}`;
  return null;
}
