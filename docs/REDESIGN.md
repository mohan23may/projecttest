# Console redesign: journeys, deployment tiers, NVIDIA catalogue, AI gateway

Reviewer feedback on the first walkthrough: the console read as a list of ~35 admin screens with dense tables, no
sequence, no guidance and no story for how a model gets from bare metal to a multi-tenant service. This file is the
design the rework follows. It changes the console's information architecture and adds four API features. Every house
rule in `CLAUDE.md` and `docs/PROGRAMME-BUILD.md` still holds (adapters with mocks, `organisation_id` on every query,
no stored prompts or outputs, `AUTH_MODE=mock` guard).

## 1. Information architecture

The sidebar follows the customer's lifecycle, not the service catalogue. Five groups and at most 16 entries; screens
that were separate entries become tabs of their parent.

| Group | Entry | Tabs (old screens folded in) |
|---|---|---|
| (top) | **Home** | journeys, guide, project health |
| Build | **Data** | datasets, retrieval collections |
| Build | **Fine-tune** | jobs, training templates, experiments |
| Build | **Evaluate** | evaluations, fine-tune and promote |
| Build | **Model registry** | own models, versions, lineage, LoRA adapters, onboarding runs |
| Deploy | **Model catalogue** | NVIDIA NIM, open models, your models; filter by task |
| Deploy | **Deployments** | deployment wizard, endpoints, serverless, batch |
| Deploy | **AI gateway** | routes and fallback, guardrails, keys and limits, cache |
| Deploy | **Playground** | chat, compare two deployments, code snippets |
| Compute | **Bare metal** | servers, images, operator view (admins) |
| Compute | **Clusters** | Kubernetes, Slurm, GPU instances |
| Compute | **Workloads** | queues, Slurm jobs, workspaces |
| Operate | **Usage and billing** | usage, invoices and reconciliation, SKUs |
| Operate | **Capacity** | quotas and reservations, regions and sovereignty |
| Operate | **Settings** | members and roles, marketplace, confidential AI |

Every list page has: a header with one primary action, a short "what this is" line, filter chips, then cards or a
compact table (max 5 columns; details open in a side sheet instead of extra columns). Empty states always say the
next step and link to the journey that fills them.

## 2. Journeys (guided flows)

Home opens with "What do you want to do?" and five journey cards. Each journey is a stepper (left rail of steps,
current step's form on the right). Steps are derived from API state, so a journey resumes where the customer is and a
step done elsewhere in the console is ticked.

| Journey | Steps |
|---|---|
| **I have a trained model** | 1 Bring the model (upload weights / registry URI / Hugging Face repo, licence check) → 2 Choose how to serve it (deployment tier, section 3) → 3 Size it (GPU recommendation) → 4 Protect it (gateway route, guardrails, key) → 5 Test it (playground) → 6 Go live (traffic, usage) |
| **Use a ready-made model** | 1 Pick from the catalogue (NVIDIA NIM or open model) → 2 Serverless or dedicated → 3 Gateway and key → 4 Try it → 5 Call it from code |
| **Fine-tune on my data** | 1 Upload data (validation) → 2 Pick a base model → 3 Train → 4 Evaluate against the base → 5 Approve → hands over to "I have a trained model" step 2 |
| **I need GPUs** | 1 What for (training / inference / both) → 2 Shape (bare metal servers, Kubernetes cluster, Slurm, single GPU instance) → 3 Region and sovereignty → 4 Reserve or on demand → 5 Access (SSH key, kubeconfig) |
| **Scale my inference** | 1 Current deployment → 2 Move up a tier (dedicated → shared llm-d, or self-managed on bare metal) → 3 Autoscaling and routing → 4 Cost check |

`GET /v1/projects/{id}/journeys` returns, for every journey, its steps with `state` (`done` | `current` | `todo` |
`blocked`), a one-line reason, and the console path and API call that completes the step. It is computed from
existing tables only; nothing new is stored.

## 3. Deployment tiers

One wizard, four tiers, shown side by side with what each costs, who runs it and how it isolates tenants.

| Tier | Runs on | Engine | Isolation | Billing |
|---|---|---|---|---|
| **Serverless** | shared pool run by the platform | NIM or vLLM pool | shared, per-key limits | per token |
| **Dedicated** | GPUs reserved for this project in the shared cluster | vLLM (the `vllm-endpoint` chart: LoRA, tensor parallel, multi-node up to 4 nodes) or a NIM container | single tenant per replica | per GPU-hour |
| **Shared fleet (llm-d)** | the project's own cluster, several models / teams | vLLM behind the llm-d inference gateway: `InferencePool` + endpoint picker, KV-cache-aware routing, optional prefill/decode split | multi-tenant within the organisation, per-model objectives | per GPU-hour of the pool |
| **Self-managed on bare metal** | bare-metal servers from Compute | the customer's choice; the console renders the manifests / Helm values | whole servers | per node-hour |

`POST /v1/deployments/plan` takes the source (catalogue item, model version or Hugging Face repo), the tier and an
expected load (requests per minute, prompt and output tokens) and returns a recommendation: GPU type and count,
tensor-parallel size, replicas, engine profile, estimated monthly cost from the BillingAdapter's prices, and the
rendered Kubernetes objects for that tier (`NIMService`, llm-d `InferencePool` and objective, `HTTPRoute`). vLLM
dedicated and shared deployments are the `vllm-endpoint` chart at the vLLM release pinned once in `api/app/config.py`:
the plan returns the chart values, the Argo CD `Application` that installs the pinned chart with them (what production
applies) and a preview of the chart's objects, including multi-node LeaderWorkerSet replicas for models larger than one
node (docs/SERVING.md). `POST /v1/deployments` creates it (an endpoint row with `tier`, through the existing endpoint
service and OrchestrationAdapter for the bare-metal and llm-d tiers).

## 4. NVIDIA catalogue

`GET /v1/inference/nim-catalogue?task=&q=` lists NVIDIA NIM microservices through a `NimCatalogueAdapter`: `mock`
(a checked-in snapshot of real NIM entries: publisher, model, task, container image, profiles, GPUs, context length,
licence) and `ngc` (the public catalogue API, if the research shows one exists that needs no key). Each item says
which tiers it can be deployed to. Deploying a NIM uses the customer's NGC key reference (stored as a secret name in
the secret store adapter, never the key).

## 5. AI gateway (NeMo Guardrails)

Per project: routes (model alias → deployments with weights and a fallback), guardrails, keys and limits, semantic
cache. Guardrails follow NeMo Guardrails' config: input rails (jailbreak detection, content safety, topic control, PII
masking) and output rails (content safety, PII masking), each backed by a safety NIM in production and by a
deterministic mock here. `POST /v1/gateway/guardrails/test` runs the project's rails over a sample text and returns
which rail fired; the text is not stored. `GET /v1/gateway/config` renders the NeMo Guardrails `config.yml`.

## 6. Guide

A right-hand panel on every page: "Next best step" (from the journeys endpoint) plus short contextual help for the
page, with action buttons. It is rule-based and deterministic, so it works offline and in the artifact; a model-backed
assistant can be added later through an adapter.

## 7. Visual design

Lighter shell (white top bar with breadcrumb, project switcher, "Guide" button; dark slim sidebar with icons), 8-px
spacing grid, cards with 12-px radius, one accent colour, status shown as dot + label, tables limited to 5 columns,
side sheets for detail, consistent page header with one primary action.
