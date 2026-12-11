// Shapes returned by the product packages' routes (api/app/products/*): bare metal (Project B), platform (Project C),
// inference (A1) and AI workloads (A2). Only the fields the console reads.

import { ApiError } from "./api";

// The API refuses work on a cluster that is still provisioning with `cluster_not_ready` and says when it will be
// ready. That is a wait, not a failure: the screens show it as a note and disable their actions.
export const notReady = (e: unknown): string | null => (e instanceof ApiError && e.code === "cluster_not_ready" ? e.message : null);

export const send = (method: string, body?: unknown): RequestInit =>
  ({ method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });

// Last 30 days in ISO form, for routes that take `from` and `to`.
export function lastDays(days: number): { from: string; to: string } {
  const to = new Date();
  to.setUTCHours(0, 0, 0, 0);
  to.setUTCDate(to.getUTCDate() + 1);
  const from = new Date(to.getTime() - days * 86400_000);
  return { from: from.toISOString(), to: to.toISOString() };
}

// ---- bare metal (B.4 to B.9)
export type BmAllocation = { id: string; name: string; gpu_type: string; nodes: number; gpus: number; sku: string; status: string;
  image_id: string | null; term: string; term_months: number; provisioning: string; acceptance: string; accepted_at: string | null;
  created_at: string; created_by: string; released_at: string | null };
export type BmHost = { id: string; name: string; serial: string; gpu_type: string; gpu_count: number; server_type: string;
  power_state: string; image_id: string | null };
export type BmAllocationDetail = BmAllocation & { hosts: BmHost[]; acceptance_report_id: string | null; sanitisation_report_ids: string[] };
export type BmImage = { id: string; name: string; os: string; kind: string; hardened: boolean; scan_status: string;
  scan_findings: string[]; supported_server_types: string[]; url: string; checksum_sha256: string };
export type BmAcceptance = { id: string; allocation_id: string; status: string; generated_at: string; accepted_at: string | null;
  accepted_by: string | null; validation: Record<string, { serial: string; gpu_type: string; passed: boolean; checks: string[] }>;
  signature: string | null; key_id: string | null };
export type BmSanitisation = { id: string; host_id: string; allocation_id: string; passed: boolean; created_at: string;
  steps: unknown; measured_boot: unknown; signature: string; key_id: string };
// Signing keys a stored signature may name: the current key first, then retired ones (products/baremetal/signing.py).
export type SigningKey = { key_id: string; status: "current" | "retired" };
export type Verify = { valid: boolean; key_id?: string; reason?: string; key_history?: SigningKey[] };
export type BmTicket = { id: string; allocation_id: string; host_id: string; replacement_host_id: string | null; reason: string;
  status: string; created_at: string; organisation_id?: string };
export type BmOperatorHost = BmHost & { site: string; rack: string; bmc_address: string; state: string; state_changed_at: string;
  in_inventory: boolean; source: string; managed: boolean; needs_sanitisation: boolean; firmware: Record<string, string>;
  organisation_id: string | null; allocation_id: string | null };
export type BmHostDetail = BmOperatorHost & { events: { from: string; to: string; reason: string; at: string }[];
  burn_in: { suite: string; passed: boolean; checks: unknown; at: string }[] };

// ---- platform (C.2 to C.13, F.4, F.5)
export type Sku = { id: string; product: string; service_key: string | null; kind: string | null; gpu_type: string | null;
  gpus: number | null; gpu_fraction: number | null; unit: string; pricing: string; billing_sku: string; regions: string[];
  list_price: string; status: string; sla: string | null; partner: string | null; blueprint: string | null; gpus_held: number };
export type ClusterShape = { id: string; type: string; gpu_type: string; gpus_per_node: number; nodes: number; min_nodes: number;
  max_nodes: number; sku: string };
export type Catalogue = { version: string; checksum: string; currency: string; changelog: { version: string; date: string; summary: string }[];
  skus: Sku[]; cluster_shapes: ClusterShape[]; kubernetes_versions: { supported: string[]; default: string };
  sla_documents: { id: string; title: string; status: string; availability_percent: number; node_recovery_minutes: number;
    region_failover_minutes: number; upgrade_policy: string; support_hours: string }[] };
export type Region = { id: string; name: string; country: string; status: string; sovereign_eligible: boolean; gpu_types: string[] };
export type Regions = { default_region: string; regions: Region[] };
export type PlatformCluster = { id: string; name: string; type: string; shape: string; sku_id: string; gpu_type: string; nodes: number;
  gpus: number; status: string; version: string; previous_version: string | null; region: string; control_plane_region: string;
  created_by: string; created_at: string; incidents?: { detected_at: string; recovered_at: string | null; recovery_seconds: number | null }[];
  failed_nodes?: number; ready_in_seconds?: number | null };
export type Instance = { id: string; name: string; sku_id: string; kind: string; pricing: string; gpu_type: string; gpus: number;
  region: string; status: string; created_by: string; launched_at: string | null; released_at: string | null };
export type Reservation = { id: string; region: string; gpu_type: string; gpus: number; months: number; starts_at: string;
  ends_at: string; status: string; created_by: string };
export type Capacity = { gpu_quota_total: number; quotas_by_gpu_type: Record<string, number>; held_total: number;
  pools: { region: string; gpu_type: string; reserved: number; in_use: number; preemptible: number; held: number }[] };
export type Contract = {
  order: { id: string; order_ref: string; status: string; created_at: string; services: string[]; skus: string[]; tenancy: string;
    connectivity: string; sovereign: boolean; billing_mode: string } | null;
  committed: { gpus: number; by_gpu_type: Record<string, number> };
  reserved: { gpus: number; pools: { region: string; gpu_type: string; gpus: number }[] };
  allocated_to_projects: { gpus: number; projects: { id: string; name: string; gpu_quota: number; held: number }[] };
  unallocated: number;
  // One capacity ledger (docs/CAPACITY-LEDGER.md): per project max(cluster, workloads) + direct.
  in_use: { gpus: number; projects?: ProjectInUse[]; pools: { region: string; gpu_type: string; reserved: number; in_use: number; preemptible: number; held: number }[] };
  sign_off: { id: string; signed_by: string; signed_at: string; terms_sha256: string; signature: string; key_id: string } | null };
export type ProjectInUse = { project_id: string; name: string; cluster_gpus: number; workload_gpus: number; direct_gpus: number; in_use: number };
export type ContractVerify = { valid: boolean; reason: string | null; signature_valid: boolean; terms_match: boolean; key_id?: string;
  key_status?: "current" | "retired" | "unknown"; key_history?: SigningKey[]; signed_at?: string };
export type Order = { id: string; order_ref: string; kind: string; status: string; detail: Record<string, unknown>; created_by: string;
  created_at: string };
export type Entitlement = { id: string; sku_id: string; region: string; order_id: string; status: string; created_at: string };
export type SovereigntyPolicy = { scope: string; project_id: string | null; sovereign: boolean; country: string | null;
  control_plane_region: string; set_by: string; set_at: string };
export type Evidence = { id: string; status: string; created_by: string; created_at: string;
  detail: { resources: { kind: string; id: string; region: string; control_plane_region: string; countries: string[]; compliant: boolean }[] } };
export type Enclave = { id: string; name: string; sku_id: string; region: string; status: string; created_by: string; created_at: string };
export type ShadowInvoice = { period_start: string; period_end: string; currency: string; total: string; pending_events: number;
  lines: { sku: string; quantity: string; unit: string; amount: string; pending_events: number }[] };
export type InvoiceCheck = { console_total: number; invoice_total: number | null; invoice_id: string | null; difference: number | null;
  matches: boolean; pending_lines: number; difference_pct?: number; tolerance_pct?: number; tolerance_amount?: number };
export type ReconciliationRun = { id: string; period_start: string; period_end: string; status: string; tolerance_pct: number;
  checks: unknown; created_at: string };
export type Invoice = { invoice_id: string; period_start: string; period_end: string; currency: string; total: string;
  lines: { sku: string; quantity: string; amount: string }[] };

// ---- inference (A1)
export type ServerlessModel = { model: string; type: string; rate_limits: { requests_per_minute: number; tokens_per_minute: number };
  prices_per_million_tokens: { input: number; cached_input: number; output: number; priority_multiplier: number;
    background_multiplier: number; batch_multiplier: number }; reserved_throughput_per_1k_tpm_hour: number };
export type CatalogueEntry = { name: string; licence_id: string; licence_approved: boolean; source_repo: string; revision: string | null;
  sha256: string | null; mirrored: boolean; model_card: Record<string, unknown>; serverless: ServerlessModel | null };
export type InferenceCatalogue = { items: CatalogueEntry[]; approved: string[];
  project_models: { model_id: string; name: string; source: string; base_model: string | null; approved: boolean; licence_id: string | null; basis: string }[] };
export type Policy = { id: string; scope: string; api_key_id: string | null; requests_per_minute: number | null; tokens_per_minute: number | null;
  token_budget: number | null; approved_models: string[] | null; updated_by: string; updated_at: string };
export type ThroughputReservation = { id: string; model: string; tokens_per_minute: number; status: string; sku: string; created_at: string;
  created_by: string; cancelled_at: string | null };
export type RouteRule = { task?: string | null; max_price_per_mtok?: number | null; targets: string[] };
export type RoutingRule = { id: string; name: string; model: string; rules: RouteRule[]; default: string[]; revision: number;
  updated_by: string; updated_at: string };
export type LoraAdapter = { id: string; endpoint_id: string; model_version_id: string; version: number | null; name: string; model: string;
  status: string; created_at: string; created_by: string };
export type OnboardingRun = { id: string; model_version_id: string; endpoint_id: string; quantisation: string; quality_tolerance: number;
  canary_percent: number; status: string; candidate_version_id: string | null; created_by: string; created_at: string; finished_at: string | null;
  steps: { step: string; status: string; [k: string]: unknown }[] };
export type Batch = { id: string; endpoint: string; input_file_id: string; completion_window: string; status: string;
  output_file_id: string | null; error_file_id: string | null; created_at: number; completed_at: number | null;
  request_counts: { total: number; completed: number; failed: number } };

// ---- AI workloads (A2)
export type Template = { key: string; name: string; kind: string; framework: string; description: string;
  defaults: { image: string; command: string[]; nodes: number; gpus_per_node: number } };
export type WorkloadJob = { id: string; name: string; template: string; kind: string; priority_class: string; gpu_type: string; gpus: number;
  status: string; message: string | null; admitted_at: string | null; finished_at: string | null; created_at: string; created_by: string };
export type Queue = { cluster_queue: string; local_queue: string; namespace: string; gpu_type: string; gpu_quota: number; gpus_admitted: number;
  borrowing: boolean; queueing_strategy: string; priority_classes: Record<string, number>; applied_at: string | null };
export type SlurmCluster = { id: string; name: string; host_cluster_id: string; gpu_type: string; status: string;
  partitions: { name: string; nodes: number; gpus_per_node: number; max_time_minutes: number }[];
  login: { host: string; port: number; ssh: string } | null; shared_fs: Record<string, unknown> | null; created_at: string; created_by: string };
export type SlurmJob = { id: string; name: string; partition: string; nodes: number; gpus_per_node: number; gpus: number; time_limit_minutes: number;
  slurm_job_id: number | null; state: string; elapsed_seconds: number; gpu_seconds: number; script_sha256: string; created_at: string; created_by: string };
export type Accounting = { cluster_id: string; gpu_seconds: number;
  jobs: { slurm_job_id: number; name: string; state: string; start: string | null; end: string | null; elapsed_seconds: number; gpus: number; gpu_seconds: number }[] };
export type Workspace = { id: string; name: string; owner: string; profile: string; image: string; gpus: number; status: string;
  url: string | null; created_at: string; stopped_at: string | null };
export type Experiment = { id: string; name: string; mlflow_name: string; mlflow_experiment_id: string; created_at: string; created_by: string };
export type RegistryVersion = { id: string; model_id: string; model_name: string; version: number; kind: string; stage: string;
  registry: { name: string; version: number }; base: { model_name: string; version: number } | null; training_job_id: string | null;
  dataset_id: string | null; evaluation: { status: string; suite: string; gate_passed: boolean | null } | null; created_at: string };
export type FineTune = { id: string; method: string; status: string; eval_suite: string; endpoint_id: string | null; created_at: string; created_by: string;
  training_job: { id: string; status: string; gpu_type: string; gpu_count: number; gpu_seconds: number; message: string | null };
  model_version: RegistryVersion | null };
export type Collection = { id: string; name: string; embedder: string; dims: number; chunk_words: number; documents: number; chunks: number;
  created_at: string; created_by: string };
export type CollectionDoc = { id: string; filename: string; size_bytes: number; chunks: number; created_at: string; created_by: string };
