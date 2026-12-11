// Shapes of the AI gateway's read routes (docs/AI-GATEWAY.md) and the data-plane helpers the playground uses.
// The data plane takes an API key, not the console sign-in; the key stays in component memory and is never stored.
import { API_URL, ApiError } from "./api";

export type Stats = { requests: number; errors: number; input_tokens: number; cached_tokens: number; output_tokens: number;
  p50_latency_ms: number | null; p95_latency_ms: number | null; p50_ttft_ms: number | null; cache_hit_rate: number; error_rate: number;
  // Inference measures (docs/MEASUREMENTS.md): TTFT, inter-token latency, time per output token, output tokens per second per
  // request, and goodput under the service-level objective in force (key, tier, project, default).
  slo_met?: number; p95_ttft_ms?: number | null; p50_itl_ms?: number | null; p95_itl_ms?: number | null; p50_tpot_ms?: number | null;
  p95_tpot_ms?: number | null; p50_output_tps?: number | null; goodput?: number | null };
export type SloTarget = { ttft_ms: number; itl_ms: number; updated_by?: string; updated_at?: string | null };
export type Slos = { default: SloTarget & { source: string }; project: SloTarget | null; tiers: (SloTarget & { tier: string })[];
  keys: (SloTarget & { key_id: string; key: string })[]; precedence: string[] };
export type ModelCost = { cost: string | null; currency: string | null; cost_per_million_tokens: string | null; cost_basis: string };
export type Analytics = { days: number; slo?: Slos; totals: Stats; by_day: (Stats & { day: string })[]; by_model: (Stats & { model: string } & Partial<ModelCost>)[];
  by_key: (Stats & { key_id: string; key: string })[]; by_tier: (Stats & { tier: string })[]; errors_by_code: { code: string; count: number }[] };
export type DeploymentMetrics = Analytics & { deployment_id: string;
  efficiency: { output_tokens_per_gpu_hour: number | null; gpu_hours_in_window: number };
  // Time per output token (inter-token latency) from the engine's own histogram, for vLLM deployments.
  engine_latency?: { metric: string; itl_p50_ms: number; itl_p95_ms: number } | null;
  // Speculative decoding acceptance from vLLM's spec_decode counters, for deployments that use it.
  speculative?: { method: string | null; metrics: string[]; acceptance_rate: number; mean_acceptance_length: number;
    draft_tokens: number; accepted_tokens: number } | null };
export type GatewayOverview = { base_url: string; formats: { name: string; path: string; stream: boolean }[]; keys: number; key_policies: number;
  project_policy: { requests_per_minute: number | null; tokens_per_minute: number | null; token_budget: number | null; approved_models: string[] | null } | null;
  routes: number; reservations: number; guardrails_on: number; service_tiers: { tier: string; price_multiplier: string; shed_rank: number }[];
  cached_input_price_fraction: string };
export type CacheStats = { from: string; to: string; items: { resource_id: string; input_tokens: number; cache_read_input_tokens: number;
  prompt_tokens: number; hit_rate: number;
  // What the cache saved: cached input tokens x (input price - cached input price), from the billing adapter; null with
  // a reason when the resource has no per-token price (for example billed by GPU time).
  saved?: number | null; currency?: string | null; saved_reason?: string | null }[] };

export const GATEWAY_BASE = `${API_URL}/v1/inference`;
export const tokensOf = (s: Pick<Stats, "input_tokens" | "cached_tokens" | "output_tokens">) => s.input_tokens + s.cached_tokens + s.output_tokens;
export const pct = (v: number | null | undefined, digits = 1) => v === null || v === undefined ? "–" : `${(v * 100).toFixed(digits).replace(/\.0$/, "")}%`;
export const ms = (v: number | null | undefined) => v === null || v === undefined ? "–" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`;

// The four service classes (A1.17). Shed first: batch, then background, standard, priority.
export const TIER_INFO: Record<string, { title: string; what: string; when: string }> = {
  priority: { title: "Priority", what: "Served first when a pool is busy; shed last.", when: "Customer-facing chat, agents on a deadline." },
  standard: { title: "Standard", what: "The default class at the published price.", when: "Most interactive traffic." },
  background: { title: "Background", what: "Runs on spare capacity; shed early under load.", when: "Evaluations, enrichment, offline jobs that can wait." },
  batch: { title: "Batch", what: "Files of requests, done within 24 hours.", when: "Large back-fills and nightly runs." },
};

export type ChatMessage = { role: "system" | "user" | "assistant"; content: string };
// One token's log probability as vLLM returns it (chat_completion/protocol.py), with the most likely alternatives.
export type TokenLogprob = { token: string; logprob: number; top_logprobs?: { token: string; logprob: number }[] };
export type ChatResult = { content: string; model: string; reasoning?: string | null; logprobs?: TokenLogprob[] | null; usage: { prompt_tokens: number; completion_tokens: number;
  prompt_tokens_details?: { cached_tokens?: number } } | null; service_tier?: string; route?: unknown;
  timing?: { ttft_ms: number; latency_ms: number }; measured: { ttft_ms: number | null; latency_ms: number } };

async function fail(res: Response): Promise<never> {
  let code = "error", message = res.statusText;
  try { const b = await res.json(); code = b.error?.code ?? b.error?.type ?? code; message = b.error?.message ?? message; } catch { /* not JSON */ }
  throw new ApiError(res.status, code, message);
}

export async function gatewayGet<T>(key: string, path: string): Promise<T> {
  const res = await fetch(`${GATEWAY_BASE}${path}`, { headers: { Authorization: `Bearer ${key}` } });
  if (!res.ok) await fail(res);
  return res.json() as Promise<T>;
}

// One chat completion, streamed when `stream` is set. Calls onDelta with the text so far. Timings are measured in the
// browser; the gateway's own `timing` is shown as well when the response carries it.
export async function chat(key: string, body: Record<string, unknown>, onDelta: (text: string) => void, signal?: AbortSignal): Promise<ChatResult> {
  const t0 = performance.now();
  const res = await fetch(`${GATEWAY_BASE}/chat/completions`, { method: "POST", signal,
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify(body.stream ? { ...body, stream_options: { include_usage: true } } : body) });
  if (!res.ok) await fail(res);
  if (!body.stream || !res.body) {
    const r = await res.json();
    const content = r.choices?.[0]?.message?.content ?? "";
    onDelta(content);
    return { content, model: r.model, usage: r.usage ?? null, service_tier: r.service_tier, route: r.route, timing: r.timing,
      reasoning: r.choices?.[0]?.message?.reasoning ?? null, logprobs: r.choices?.[0]?.logprobs?.content ?? null,
      measured: { ttft_ms: null, latency_ms: performance.now() - t0 } };
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "", text = "", reasoning = "", ttft: number | null = null, model = String(body.model), usage = null, tier: string | undefined, timing;
  const logprobs: TokenLogprob[] = [];
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      const data = block.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).trim()).join("");
      if (!data || data === "[DONE]") continue;
      const chunk = JSON.parse(data);
      model = chunk.model ?? model;
      if (chunk.usage) usage = chunk.usage;
      if (chunk.service_tier) tier = chunk.service_tier;
      if (chunk.timing) timing = chunk.timing;
      const think = chunk.choices?.[0]?.delta?.reasoning;
      if (think) { if (ttft === null) ttft = performance.now() - t0; reasoning += think; }
      const lp = chunk.choices?.[0]?.logprobs?.content;
      if (Array.isArray(lp)) logprobs.push(...lp);
      const delta = chunk.choices?.[0]?.delta?.content;
      if (delta) {
        if (ttft === null) ttft = performance.now() - t0;
        text += delta;
        onDelta(text);
      }
    }
  }
  return { content: text, model, usage, service_tier: tier, timing, reasoning: reasoning || null, logprobs: logprobs.length ? logprobs : null,
    measured: { ttft_ms: ttft, latency_ms: performance.now() - t0 } };
}

// Code for the same request in three languages and two API formats.
export type CodeLang = "curl" | "python" | "javascript";
export type ApiFormat = "openai" | "anthropic";
export function codeFor(lang: CodeLang, format: ApiFormat, o: { model: string; system?: string; prompt?: string; temperature?: number;
  max_tokens?: number; top_p?: number; service_tier?: string; stream?: boolean }): string {
  const prompt = (o.prompt || "Hello").replaceAll("\\", "\\\\").replaceAll('"', '\\"').replaceAll("\n", "\\n");
  const system = o.system?.replaceAll("\\", "\\\\").replaceAll('"', '\\"').replaceAll("\n", "\\n");
  const tier = o.service_tier && o.service_tier !== "standard" ? o.service_tier : undefined;
  const max = o.max_tokens ?? 256;
  if (format === "anthropic") {
    const base = `${GATEWAY_BASE}/anthropic`;
    if (lang === "curl") return `curl ${base}/v1/messages \\
  -H "x-api-key: $API_KEY" \\
  -H "anthropic-version: 2023-06-01" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "${o.model}",
    "max_tokens": ${max},${system ? `\n    "system": "${system.replaceAll("'", "'\\''")}",` : ""}${o.temperature !== undefined ? `\n    "temperature": ${o.temperature},` : ""}${tier ? `\n    "service_tier": "${tier}",` : ""}
    "messages": [{"role": "user", "content": "${prompt.replaceAll("'", "'\\''")}"}]
  }'`;
    if (lang === "python") return `import os
from anthropic import Anthropic

client = Anthropic(base_url="${base}", api_key=os.environ["API_KEY"])
message = client.messages.create(
    model="${o.model}",
    max_tokens=${max},${system ? `\n    system="${system}",` : ""}${o.temperature !== undefined ? `\n    temperature=${o.temperature},` : ""}${tier ? `\n    extra_body={"service_tier": "${tier}"},` : ""}
    messages=[{"role": "user", "content": "${prompt}"}],
)
print(message.content[0].text)`;
    return `import Anthropic from "@anthropic-ai/sdk";

const client = new Anthropic({ baseURL: "${base}", apiKey: process.env.API_KEY });
const message = await client.messages.create({
  model: "${o.model}",
  max_tokens: ${max},${system ? `\n  system: "${system}",` : ""}${o.temperature !== undefined ? `\n  temperature: ${o.temperature},` : ""}
  messages: [{ role: "user", content: "${prompt}" }],
});
console.log(message.content[0].text);`;
  }
  const msgs = [...(system ? [`{"role": "system", "content": "${system}"}`] : []), `{"role": "user", "content": "${prompt}"}`];
  if (lang === "curl") return `curl ${GATEWAY_BASE}/chat/completions \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "${o.model}",
    "messages": [
      ${msgs.map((m) => m.replaceAll("'", "'\\''")).join(",\n      ")}
    ],${o.temperature !== undefined ? `\n    "temperature": ${o.temperature},` : ""}${o.top_p !== undefined && o.top_p !== 1 ? `\n    "top_p": ${o.top_p},` : ""}
    "max_tokens": ${max}${tier ? `,\n    "service_tier": "${tier}"` : ""}${o.stream ? `,\n    "stream": true` : ""}
  }'`;
  if (lang === "python") return `import os
from openai import OpenAI

client = OpenAI(base_url="${GATEWAY_BASE}", api_key=os.environ["API_KEY"])
${o.stream ? "stream" : "response"} = client.chat.completions.create(
    model="${o.model}",
    messages=[
        ${msgs.join(",\n        ")},
    ],${o.temperature !== undefined ? `\n    temperature=${o.temperature},` : ""}${o.top_p !== undefined && o.top_p !== 1 ? `\n    top_p=${o.top_p},` : ""}
    max_tokens=${max},${tier ? `\n    service_tier="${tier}",` : ""}${o.stream ? "\n    stream=True," : ""}
)
${o.stream ? `for chunk in stream:
    print(chunk.choices[0].delta.content or "", end="")` : "print(response.choices[0].message.content)"}`;
  return `import OpenAI from "openai";

const client = new OpenAI({ baseURL: "${GATEWAY_BASE}", apiKey: process.env.API_KEY });
const ${o.stream ? "stream" : "response"} = await client.chat.completions.create({
  model: "${o.model}",
  messages: [
    ${msgs.map((m) => m.replace(/"role": /, "role: ").replace(/"content": /, "content: ")).join(",\n    ")},
  ],${o.temperature !== undefined ? `\n  temperature: ${o.temperature},` : ""}${o.top_p !== undefined && o.top_p !== 1 ? `\n  top_p: ${o.top_p},` : ""}
  max_tokens: ${max},${tier ? `\n  service_tier: "${tier}",` : ""}${o.stream ? "\n  stream: true," : ""}
});
${o.stream ? `for await (const chunk of stream) process.stdout.write(chunk.choices[0]?.delta?.content ?? "");` : "console.log(response.choices[0].message.content);"}`;
}
