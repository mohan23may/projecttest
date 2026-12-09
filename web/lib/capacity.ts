// Shapes of the capacity planning routes (api/app/products/capacity, docs/FORECAST.md). Only the fields the console reads.
import type { Cost } from "./assistant";

export const STAGES = ["idea", "proposed", "approved", "committed"] as const;
export type Stage = (typeof STAGES)[number];
export const KINDS: { key: string; label: string }[] = [
  { key: "training", label: "Training" }, { key: "fine_tuning", label: "Fine-tuning" },
  { key: "inference", label: "Inference" }, { key: "batch", label: "Batch" }];
export const STAGE_TONE: Record<Stage, "neutral" | "info" | "accent" | "ok"> = { idea: "neutral", proposed: "info", approved: "accent", committed: "ok" };

export type DemandItem = { id: string; project_id: string; project: string | null; name: string; kind: string; gpu_type: string; gpu_count: number;
  start_month: string; duration_months: number | null; every_months: number | null; ongoing: boolean; stage: Stage; likelihood: number;
  region: string; note: string | null; created_by: string; created_at: string; updated_at: string; decided_by: string | null; decided_at: string | null };
export type DemandList = { items: DemandItem[]; stages: Record<Stage, number> };

export type Demand = { baseline: number; pipeline: number; p50: number; p90: number; committed: number };
export type Supply = { reserved: number; on_demand: number; total: number; binding: "quota" | "pool" };
export type MonthRow = { month: string; label: string; demand: Demand; supply: Supply | null; gap: number | null; gap_p90: number | null;
  status: "short" | "at_risk" | "ok" | null; reserved_utilisation_pct: number | null };
export type Series = { gpu_type: string; quota: number | null; quota_scope: string | null; pool: number | null; regions: string[]; months: MonthRow[] };
export type Contributor = { project_id: string; project: string | null; item_id: string | null; name: string; kind: string; stage: Stage | null; gpus: number };
export type Shortfall = { gpu_type: string; region: string | null; first_month: string; first_label: string; last_month: string; months_short: number;
  first_risk_month: string; peak_month: string; peak_label: string; peak_gap: number; gpus_needed: number; binding: "quota" | "pool";
  demand_p50: number; demand_p90: number; supply: number; contributors: Contributor[] };
export type Recommendation = { id: string; kind: "reserve" | "raise_quota" | "move" | "release"; gpu_type: string; region: string | null; title: string;
  recommended: boolean; why: string; numbers: Record<string, unknown>; assumptions: string[]; citations: string[]; cost: Cost;
  draft: { form: string; fields: Record<string, unknown> } | null; page: string | null };
export type Forecast = { organisation_id: string; scope: "organisation" | "project"; project_id: string | null; generated_at: string;
  data_as_of: string | null; horizon: number; scenario: "committed" | "likely" | "all"; billing_mode: string; currency: string | null;
  months: { month: string; label: string }[]; method: Record<string, string | number>; assumptions: string[]; series: Series[];
  shortfalls: Shortfall[]; projects: { project_id: string; project: string | null; baseline: Record<string, number>; trend: Record<string, number>;
    history_days: number | null; items: number }[];
  items: (DemandItem & { included: boolean; by_month: number[] })[]; recommendations: Recommendation[];
  provisioning: { project_id: string; project: string | null; resource_id: string; name: string; kind: "cluster" | "bare_metal"; gpu_type: string;
    gpus: number; region: string; status: "provisioning" | "awaiting_acceptance" }[];
  data_gaps: { source: string; reason: string }[]; citations: { id: string; label: string; resource: string; page: string }[] };

// "Dec 2026" for "2026-12".
const NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const monthLabel = (m: string) => { const [y, mm] = m.split("-").map(Number); return `${NAMES[mm - 1]} ${y}`; };
export function monthFrom(offset: number): string {
  const d = new Date();
  const i = d.getUTCFullYear() * 12 + d.getUTCMonth() + offset;
  return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}`;
}
export const n1 = (x: number) => x.toLocaleString("en-AU", { maximumFractionDigits: 1 });
export function termText(i: Pick<DemandItem, "duration_months" | "every_months">): string {
  if (i.every_months) return `${i.duration_months ?? 1} mo every ${i.every_months} mo`;
  if (i.duration_months == null) return "Ongoing";
  return `${i.duration_months} ${i.duration_months === 1 ? "month" : "months"}`;
}
