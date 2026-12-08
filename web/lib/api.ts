// Typed fetch wrapper for the console API. Development sign-in sends `Bearer dev:<email>` (AUTH_MODE=mock only).
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const USER_KEY = "console.user";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

export function currentUser(): string | null {
  return typeof window === "undefined" ? null : window.localStorage.getItem(USER_KEY);
}

export function signIn(email: string) {
  window.localStorage.setItem(USER_KEY, email);
}

export function signOut() {
  window.localStorage.removeItem(USER_KEY);
}

function headers(extra?: HeadersInit): HeadersInit {
  const user = currentUser();
  return { ...(user ? { Authorization: `Bearer dev:${user}` } : {}), ...(extra ?? {}) };
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: headers({ ...(init?.body ? { "Content-Type": "application/json" } : {}), ...(init?.headers ?? {}) }),
  });
  if (!res.ok) {
    let code = "error", message = res.statusText;
    try {
      const body = await res.json();
      code = body.error?.code ?? code;
      message = body.error?.message ?? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body));
    } catch { /* not JSON */ }
    throw new ApiError(res.status, code, message);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

export async function download(path: string, filename: string) {
  const res = await fetch(`${API_URL}${path}`, { headers: headers() });
  if (!res.ok) throw new ApiError(res.status, "download_failed", res.statusText);
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

export function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

// Shapes returned by the API (subset used by the console).
export type Project = { id: string; name: string; environment: string; status: string; gpu_quota: number;
  monthly_budget: number | null; services: string[]; clusters: { id: string; name: string; namespace: string }[] };
export type Access = { project_id: string; is_org_admin: boolean;
  services: { key: string; name: string; layer: string; screens: string; state: string; actions: string[] }[] };
export type Page<T> = { items: T[]; next_cursor: string | null };
export type Version = { id: string; version: number; stage: string; kind: string; artifact_uri: string; created_at: string;
  created_by: string; registry_version: number };
export type Model = { id: string; name: string; source: string; base_model: string | null; description: string | null;
  license: string | null; latest_version: Version | null };
export type Route = { model_version_id: string; model_name: string; version: number; kind: string; traffic_percent: number;
  role: "stable" | "canary" };
export type Endpoint = { id: string; name: string; type: string; gpu_type: string | null; min_replicas: number;
  max_replicas: number; routing: string; status: string; url: string | null; model: string; routes: Route[];
  canary: { canary_version_id: string; stable_version_id: string } | null };
export type Job = { id: string; status: string; base_model: string; gpu_type: string; gpu_count: number; gpu_seconds: number;
  model_id: string; model_version_id: string | null; dataset_id: string; created_at: string; message: string | null };
export type Dataset = { id: string; name: string; status: string; rows: number | null; size_bytes: number | null; created_at: string };
export type Evaluation = { id: string; model_version_id: string; baseline_version_id: string; suite: string; status: string;
  gate_passed: boolean | null; results: { tasks: Record<string, { candidate: number; baseline: number; delta: number; passed: boolean }> } | null;
  created_at: string };
export type ApiKey = { id: string; name: string; last_four: string; created_by: string; created_at: string; revoked_at: string | null };
export type UsageLine = { project: string; service_key: string; resource_kind: string; resource_name: string; meter: string;
  quantity: number; unit: string; sku: string; day: string; pricing_quantity: number | null; pricing_unit: string | null;
  unit_price: number | null; contract_price: boolean; amount: number | null };
export type UsageGroup = { key: string; quantity_by_unit: Record<string, number>; amount: number | null };
export type Usage = { billing_mode: "usage" | "contract"; currency: string | null; from: string; to: string; data_as_of: string;
  lines: UsageLine[]; group_by: string; groups: UsageGroup[];
  totals: { gpu_hours: number; training_gpu_hours: number; serving_gpu_hours: number; tokens: number; amount: number | null;
    by_meter: Record<string, number> } };
