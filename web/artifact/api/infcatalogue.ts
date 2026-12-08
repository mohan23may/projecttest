// products/inference/catalogue.py: licence and provenance, the serverless pool, multipliers.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { Row } from "./core";
import { find } from "./state";

export const APPROVED_LICENCES = ["Apache-2.0", "MIT", "Llama 3.1 Community License", "Llama 3.3 Community License"];

export const CATALOGUE_PROVENANCE: Record<string, { licence_id: string; source_repo: string; card: Row }> = {
  "llama-3.1-8b-instruct": { licence_id: "Llama 3.1 Community License", source_repo: "meta-llama/Llama-3.1-8B-Instruct",
    card: { parameters: "8B", task: "chat", languages: ["en", "de", "fr", "it", "pt", "hi", "es", "th"] } },
  "llama-3.3-70b-instruct": { licence_id: "Llama 3.3 Community License", source_repo: "meta-llama/Llama-3.3-70B-Instruct",
    card: { parameters: "70B", task: "chat" } },
  "qwen2.5-0.5b-instruct": { licence_id: "Apache-2.0", source_repo: "Qwen/Qwen2.5-0.5B-Instruct", card: { parameters: "0.5B", task: "chat" } },
  "qwen2.5-1.5b-instruct": { licence_id: "Apache-2.0", source_repo: "Qwen/Qwen2.5-1.5B-Instruct", card: { parameters: "1.5B", task: "chat" } },
  "qwen2.5-7b-instruct": { licence_id: "Apache-2.0", source_repo: "Qwen/Qwen2.5-7B-Instruct", card: { parameters: "7B", task: "chat" } },
  "mistral-7b-instruct-v0.3": { licence_id: "Apache-2.0", source_repo: "mistralai/Mistral-7B-Instruct-v0.3", card: { parameters: "7B", task: "chat" } },
  "gpt-oss-20b": { licence_id: "Apache-2.0", source_repo: "openai/gpt-oss-20b", card: { parameters: "21B (mixture of experts)", task: "chat" } },
  "qwen2.5-vl-7b-instruct": { licence_id: "Apache-2.0", source_repo: "Qwen/Qwen2.5-VL-7B-Instruct",
    card: { parameters: "8B", task: "chat", modalities: ["text", "image"] } },
  "bge-m3": { licence_id: "MIT", source_repo: "BAAI/bge-m3", card: { parameters: "568M", task: "embedding" } },
  "bge-reranker-v2-m3": { licence_id: "Apache-2.0", source_repo: "BAAI/bge-reranker-v2-m3", card: { parameters: "568M", task: "rerank" } },
};

export const SERVERLESS: Record<string, Row> = {
  "llama-3.1-8b-instruct": { type: "chat", rpm: 600, tpm: 200_000, pool_tpm: 2_000_000, price_input: 0.10, price_output: 0.20 },
  "llama-3.3-70b-instruct": { type: "chat", rpm: 300, tpm: 100_000, pool_tpm: 1_000_000, price_input: 0.60, price_output: 0.80 },
  "qwen2.5-7b-instruct": { type: "chat", rpm: 600, tpm: 200_000, pool_tpm: 2_000_000, price_input: 0.10, price_output: 0.20 },
  "mistral-7b-instruct-v0.3": { type: "chat", rpm: 600, tpm: 200_000, pool_tpm: 2_000_000, price_input: 0.10, price_output: 0.20 },
  "gpt-oss-20b": { type: "chat", rpm: 300, tpm: 150_000, pool_tpm: 1_500_000, price_input: 0.07, price_output: 0.30 },
  "bge-m3": { type: "embedding", rpm: 1200, tpm: 500_000, pool_tpm: 5_000_000, dimensions: 1024, price_input: 0.02, price_output: 0 },
  "bge-reranker-v2-m3": { type: "rerank", rpm: 1200, tpm: 500_000, pool_tpm: 5_000_000, price_input: 0.02, price_output: 0 },
};

export const TIER_MULTIPLIER: Record<string, number> = { standard: 1, priority: 1.5, background: 0.25 };
export const BATCH_MULTIPLIER = 0.5;
export const CACHED_FRACTION = 0.25;
export const RESERVED_PER_KTPM_HOUR = 0.05;

export const approvedLicence = (l: string | null | undefined) => l != null && APPROVED_LICENCES.includes(l);

export function serverlessEntry(name: string) {
  const s = SERVERLESS[name];
  return { model: name, type: s.type, rate_limits: { requests_per_minute: s.rpm, tokens_per_minute: s.tpm },
    prices_per_million_tokens: { input: s.price_input, cached_input: s.price_input * CACHED_FRACTION, output: s.price_output,
      priority_multiplier: TIER_MULTIPLIER.priority, background_multiplier: TIER_MULTIPLIER.background,
      batch_multiplier: BATCH_MULTIPLIER },
    reserved_throughput_per_1k_tpm_hour: RESERVED_PER_KTPM_HOUR };
}

export function catalogueEntry(name: string) {
  const p = CATALOGUE_PROVENANCE[name];
  return { name, licence_id: p.licence_id, licence_approved: approvedLicence(p.licence_id), source_repo: p.source_repo,
    revision: null, sha256: null, mirrored: false, model_card: p.card, serverless: name in SERVERLESS ? serverlessEntry(name) : null };
}

export function publishedServerless(): Record<string, Row> {
  const out: Record<string, Row> = {};
  for (const [name, s] of Object.entries(SERVERLESS)) {
    if (!approvedLicence(CATALOGUE_PROVENANCE[name].licence_id)) continue;
    out[name] = { type: s.type, rpm: s.rpm, tpm: s.tpm, pool_tpm: s.pool_tpm, price_output: s.price_output, dimensions: s.dimensions ?? 1024 };
  }
  return out;
}

const byRepo = (repo: string) => Object.keys(CATALOGUE_PROVENANCE).find((n) => CATALOGUE_PROVENANCE[n].source_repo === repo) ?? null;

export function licenceStatus(model: Row): { approved: boolean; licence_id: string | null; basis: string } {
  if (model.organisation_id != null) {
    const rec = find("inf_model_provenance", (r) => r.model_id === model.id && r.organisation_id === model.organisation_id);
    if (rec) return { approved: approvedLicence(rec.licence_id), licence_id: rec.licence_id, basis: "provenance_record" };
  }
  if (model.source === "catalogue") {
    const p = CATALOGUE_PROVENANCE[model.name];
    const licence = p ? p.licence_id : model.license;
    return { approved: approvedLicence(licence), licence_id: licence, basis: "catalogue" };
  }
  if (model.base_model) {
    const name = byRepo(model.base_model);
    if (name === null) return { approved: false, licence_id: null, basis: "unknown_base_model" };
    const licence = CATALOGUE_PROVENANCE[name].licence_id;
    return { approved: approvedLicence(licence), licence_id: licence, basis: `base_model:${name}` };
  }
  return { approved: true, licence_id: null, basis: "customer_attested" };
}

export class LifecycleError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

export function checkDeployable(model: Row): void {
  const st = licenceStatus(model);
  if (!st.approved) {
    const why = st.basis === "unknown_base_model" ? "an unknown base model" : `licence '${st.licence_id}'`;
    throw new LifecycleError(409, "licence_not_approved", `${model.name} has ${why}, which is not on the approved list`);
  }
}
