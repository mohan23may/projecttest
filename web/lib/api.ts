// Typed fetch wrapper for the console API. Two sign-in modes, chosen at build time (NEXT_PUBLIC_AUTH_MODE):
// - "mock" (default; the API runs with AUTH_MODE=mock): development sign-in. The chosen sample user's email is kept in
//   localStorage and sent as `Bearer dev:<email>`. Never used against a real deployment.
// - "oidc": the console and the API sit behind oauth2-proxy (deploy/components/oauth2-proxy) on one origin. The browser
//   holds only the proxy's HttpOnly session cookie: no token or email is stored in the browser. Who is signed in comes
//   from GET /v1/me; sign-out goes through the proxy's sign-out URL, which also ends the Keycloak session.
import { announceMutation } from "./events";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const AUTH_MODE: "mock" | "oidc" = process.env.NEXT_PUBLIC_AUTH_MODE === "oidc" ? "oidc" : "mock";
// oauth2-proxy's sign-out; in production its `rd` parameter names Keycloak's end-session URL (docs/IDENTITY-AND-ROLES.md).
export const SIGN_OUT_URL = process.env.NEXT_PUBLIC_SIGN_OUT_URL || "/oauth2/sign_out";
export const SIGN_IN_URL = "/oauth2/start";
const USER_KEY = "console.user";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public errors?: { field: string; reason: string }[]) {
    super(message);
  }
}

// ---- who is signed in

export type Me = { email: string; organisation: { id: string; name: string }; is_org_admin: boolean; auth_mode: string;
  token_expires_at: number | null };
let me: Me | null = null;                       // oidc: in memory only, from /v1/me
const meListeners = new Set<() => void>();

export function onUserChange(listener: () => void): () => void {
  meListeners.add(listener);
  return () => { meListeners.delete(listener); };
}

export async function loadMe(): Promise<Me | null> {
  try {
    me = await api<Me>("/v1/me");
  } catch {
    me = null;
  }
  meListeners.forEach((l) => l());
  return me;
}

export function currentUser(): string | null {
  if (typeof window === "undefined") return null;
  if (AUTH_MODE === "oidc") return me?.email ?? null;
  return window.localStorage.getItem(USER_KEY);
}

// Development sign-in only (AUTH_MODE=mock). With single sign-on the user signs in at the identity provider.
export function signIn(email: string) {
  if (AUTH_MODE !== "mock") throw new Error("Development sign-in is only available in mock mode");
  window.localStorage.setItem(USER_KEY, email);
}

// Writes the sign-out to the audit log, then ends the session. In oidc mode the browser leaves for the proxy's sign-out
// URL and the returned promise does not settle.
export function signOut(): Promise<void> {
  const recorded = fetch(`${API_URL}/v1/auth/sign-out`, { method: "POST", headers: headers() }).catch(() => undefined);
  if (AUTH_MODE === "oidc") {
    me = null;
    return recorded.then(() => { window.location.assign(SIGN_OUT_URL); return new Promise<void>(() => undefined); });
  }
  window.localStorage.removeItem(USER_KEY);
  return Promise.resolve();
}

function headers(extra?: HeadersInit): HeadersInit {
  if (AUTH_MODE === "oidc") return { "X-Console-Request": "1", ...(extra ?? {}) };
  const user = currentUser();
  return { ...(user ? { Authorization: `Bearer dev:${user}` } : {}), ...(extra ?? {}) };
}

// oidc: an expired session sends the browser through the sign-in again, back to the same page. A 401
// `step_up_required` (contract accept, reservations, invoices: the API wants a stronger sign-in, RFC 9470) signs in
// again with the `acr_values` the API named, so Keycloak asks for the second factor. oauth2-proxy forwards
// `acr_values` from /oauth2/start to Keycloak only when its provider lists it under `loginURLParameters` with an
// `allow` rule (oauth2-proxy v7.15.6 pkg/apis/options/login_url_parameters.go, providers.go:115-116). Mock mode has
// no step-up.
export function stepUpUrl(acrValues: string, here: string): string {
  return `${SIGN_IN_URL}?${new URLSearchParams({ rd: here, acr_values: acrValues }).toString()}`;
}
function reauthenticate(res: Response, code: string, acrValues: string | undefined) {
  if (AUTH_MODE !== "oidc" || res.status !== 401 || typeof window === "undefined") return;
  const here = window.location.pathname + window.location.search;
  if (code === "step_up_required" && acrValues) window.location.assign(stepUpUrl(acrValues, here));
  else window.location.assign(`${SIGN_IN_URL}?rd=${encodeURIComponent(here)}`);
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: headers({ ...(init?.body ? { "Content-Type": "application/json" } : {}), ...(init?.headers ?? {}) }),
  });
  if (!res.ok) {
    let code = "error", message = res.statusText, errors, acrValues: string | undefined;
    try {
      const body = await res.json();
      code = body.error?.code ?? code;
      errors = body.error?.errors;
      acrValues = body.error?.acr_values;
      message = body.error?.message ?? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body));
    } catch { /* not JSON */ }
    if (path !== "/v1/me") reauthenticate(res, code, acrValues);
    throw new ApiError(res.status, code, message, errors);
  }
  const method = (init?.method ?? "GET").toUpperCase();
  // A change went through: the assistant panel re-plans so the step it belongs to shows as done (docs/ASSISTANT.md).
  // Its own routes are read-only POSTs and are not announced.
  if (method !== "GET" && !path.startsWith("/v1/assistant/")) announceMutation(method, path);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

// A plain-text route (YAML manifests).
export async function apiText(path: string): Promise<string> {
  const res = await fetch(`${API_URL}${path}`, { headers: headers() });
  if (!res.ok) throw new ApiError(res.status, "error", res.statusText);
  return res.text();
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
export type Route = { model_version_id: string; model_name: string; base_model?: string | null; version: number; kind: string; traffic_percent: number;
  role: "stable" | "canary" };
export type Endpoint = { id: string; name: string; type: string; gpu_type: string | null; min_replicas: number;
  max_replicas: number; routing: string; status: string; url: string | null; model: string; routes: Route[];
  canary: { canary_version_id: string; stable_version_id: string } | null };
export type JobProgress = { epoch?: number; step?: number; total_steps?: number; loss?: number; final_loss?: number | null;
  steps?: number; device?: string; loss_by_epoch?: { epoch: number; mean_loss: number }[] };
export type Job = { id: string; status: string; base_model: string; gpu_type: string; gpu_count: number; gpu_seconds: number;
  model_id: string; model_version_id: string | null; dataset_id: string; created_at: string; started_at: string | null;
  finished_at: string | null; message: string | null; hyperparams: Record<string, number>; output_uri: string | null;
  progress: JobProgress };
export type DocumentReport = { files: { file: string; chunks: number; records: number; words: number }[];
  skipped: { file: string; reason: string }[]; words: number };
export type Validation = { valid_rows: number; error_count: number; errors: { line: number; reason: string }[];
  shape: Record<string, number>; documents?: DocumentReport };
export type Dataset = { id: string; name: string; status: string; format: string; uri?: string; kind?: string; classification?: string; rows: number | null; size_bytes: number | null;
  created_at: string; validation: Validation | null; upload?: { url: string; method: string } | null };
export type Evaluation = { id: string; model_version_id: string; baseline_version_id: string; suite: string; status: string;
  gate_passed: boolean | null; results: { tasks: Record<string, { candidate: number; baseline: number; delta: number; passed: boolean }> } | null;
  created_at: string };
export type ApiKey = { id: string; name: string; last_four: string; created_by: string; created_at: string; revoked_at: string | null };
export type UsageLine = { project: string; service_key: string; resource_id?: string; resource_kind: string; resource_name: string; meter: string;
  quantity: number; unit: string; sku: string; day: string; pricing_quantity: number | null; pricing_unit: string | null;
  unit_price: number | null; contract_price: boolean; amount: number | null; rating?: "rated" | "pending" | null };
export type RateCard = { billing_mode: string; synced_at: string | null; prices: { sku: string; meter: string; pricing_unit: string;
  unit_price: number; currency: string; contract_price: boolean; valid_from: string | null; valid_to: string | null }[] };
export type UsageGroup = { key: string; quantity_by_unit: Record<string, number>; amount: number | null };
export type Usage = { billing_mode: "usage" | "contract"; currency: string | null; from: string; to: string; data_as_of: string;
  collected_at?: string | null; amounts_as_of?: string | null;
  lines: UsageLine[]; group_by: string; groups: UsageGroup[];
  totals: { gpu_hours: number; training_gpu_hours: number; serving_gpu_hours: number; tokens: number; amount: number | null;
    by_meter: Record<string, number>; node_hours?: number; pending_lines?: number } };

// Follows a server-sent-events route with the sign-in header (EventSource cannot send one). Calls onLine per `data:`
// line and resolves with the `event: end` data. Abort with the signal.
export async function followEvents(path: string, onLine: (line: string) => void, signal: AbortSignal): Promise<string | null> {
  const res = await fetch(`${API_URL}${path}`, { headers: headers(), signal });
  if (!res.ok || !res.body) throw new ApiError(res.status, "stream_failed", res.statusText);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return null;
    buf += value;
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      const data = block.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trimStart()).join("\n");
      if (block.startsWith("event: end")) return data;
      onLine(data);
    }
  }
}
