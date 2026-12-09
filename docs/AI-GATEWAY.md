# The AI gateway: what the programme document asks for and where it is built

The programme document (v5.0) puts a gateway in front of every inference product: the Rafay Token Router in the stack
(section 3.6: "model deployments, gateway policy, API keys, token metering"), with the Gateway API Inference
Extension and Envoy AI Gateway as the fallback and NeMo Guardrails as an option. Section 14 benchmarks the inference
product against Fireworks AI, and most of the gaps it closes are gateway features. This file maps each one to the
API and to the console's **AI gateway** screen.

| Programme item | What it asks for | API | Console (AI gateway tab) |
|---|---|---|---|
| A1.3 Gateway policy | API keys, rate limits, token budgets, approved-model lists; over-budget and unapproved requests refused | `/v1/api-keys`, `/v1/inference/policies` (project and per key) | Keys and policies |
| A1.5 Token metering | Token collector to the ledger; reconciliation against endpoint counts | metering adapter, `/v1/inference/reconciliation` | Overview (tokens), Usage |
| A1.14 Prompt caching | Cached tokens metered as their own line and priced lower; hit rate reported | `/v1/inference/cache-stats`; cached input at 25% of the input price | Caching |
| A1.15 Cache-aware routing | llm-d scheduler or Dynamo router behind the gateway; session affinity | shared tier (`/v1/deployments`, tier `shared`): InferencePool + endpoint picker | Deployments (shared fleet) |
| A1.17 Service tiers | Standard, Priority, Background at the gateway with a shedding order | `service_tier` on every request; shed order batch → background → standard → priority | Service tiers and reserved throughput |
| A1.18 Reserved throughput | Guaranteed tokens per minute on a dedicated pool | `/v1/inference/reservations` | Service tiers and reserved throughput |
| A1.19 Model routing | Route by task and cost with fall-back chains; a rule change needs no client change | `/v1/inference/routes` (`model: route/<name>`) | Routing and fallback |
| A1.20 API breadth | OpenAI Chat Completions and Responses, Anthropic Messages, structured output, tools, embeddings, rerank | `/v1/inference/chat/completions`, `/responses`, `/anthropic/v1/messages`, `/embeddings`, `/rerank` | Connect (base URL, formats, code) |
| 3.6 NeMo Guardrails (option) | Content controls in front of endpoints | `/v1/gateway/guardrails`, `/guardrails/test`, `/config` | Guardrails |
| Observability (section 14.5 tests; A1.23, F.6) | Throughput, latency, errors per model; GPU utilisation (busy = DCGM SM active) and idle cost per deployment; tokens per GPU-hour and cost per million tokens against the serverless price of the same tokens | `/v1/gateway/analytics`, `/v1/deployments/{id}/metrics`, `/v1/utilisation`, `/v1/utilisation/tokens` (operators: `/v1/internal/fleet/utilisation`, `/token-economics`; see `docs/FLEET.md`) | Overview; deployment detail |

Overview also reports the inference measures of docs/MEASUREMENTS.md:
- TTFT, inter-token latency and time per output token at p50 and p95;
- output speed per request;
- goodput, the share of requests that met the service-level objective set per project, tier or key (`/v1/gateway/slo`);
- cost per 1M tokens by model from the BillingAdapter.

What the gateway records per request is counts and timings only: tokens, latency, time to first token, a histogram of
inter-token gaps, time per output token, service tier and refusal code. Prompts and outputs are never stored (house rule 3).

## How the console compares with Fireworks AI's

Fireworks organises its console around a model library (each model with its serverless price per million tokens,
context length and what it can do), a playground with parameters and "view code", deployments with autoscaling and
per-deployment metrics, API keys, and usage. The redesigned console follows the same shape:

| Fireworks | This console |
|---|---|
| Model library with price, context and badges | Model catalogue: NVIDIA NIM, open and your models, with serverless prices, context, tiers and "Try" / "Deploy" |
| Playground with parameters, system prompt, view code, compare | Playground: model picker (serverless, deployments, routes), parameters, code in curl, Python and JavaScript, side-by-side compare |
| Deployment ladder: serverless, reserved throughput, on-demand dedicated, sovereign | Serverless, reserved throughput, dedicated, shared llm-d fleet, self-managed bare metal |
| Deployment page with replicas, autoscaling and metrics | Deployment detail: status, autoscaling (min, max, scale to zero), requests, tokens, latency p50/p95, cache hit rate |
| API keys and usage | AI gateway (keys, policies, tiers, routing, caching, guardrails, analytics) and Usage and billing |

What Fireworks has that this build does not: its own serving engine (FireAttention, FireOptimizer), reinforcement
fine-tuning, and 27 regions. Section 14 of the programme document sets out how the performance gap is measured (test
P14) rather than assumed.
