# AI Cloud reference stack: script

`ai-cloud-reference-stack.mp4` (8 minutes 58 seconds, 1440x900, H.264 with AAC) walks AI Cloud for enterprise
architects and buyers, layer by layer in the order of the reference stack page: the stack overview, enterprise sign-in
and security, the gateway and policy layer, inference serving, models and training, orchestration, compute and bare
metal, deployment profiles, usage and billing, and what is still open. The reference stack page (its data arrays are the
source of truth for what is built, pinned or a gap) is used as the visual between sections: the video opens on its
stack diagram, returns to it with the current layer framed, and shows its sign-in flow, security controls, deployment
profiles, adopt-or-build table and gap list. The narration claims no more than that page says.

The console parts were recorded against the in-browser build (`web/artifact/dist`, built from `9f93b1c`): the API runs
in the browser on simulated back ends, so training, model replies, GPUs, clusters and partner systems are all
simulated, and the data is the build's Harbour Bank sample (a fictitious bank; projects support-assistant,
platform-lab and risk-models). The voice is generated offline with Piper (en_US lessac voice). Numbers in the narration
(goodput, time per output token, MFU, judge win rate) were read from the same API the screens use, formatted as the
screens format them, just before recording; they match the frames.

## Set-up before recording (off camera, through the in-page API)

- A dedicated deployment `support-qwen` of the Qwen 2.5 7B base (the catalogue version, one H200), so a LoRA checkpoint
  has a deployment of its base to load onto and a deployment has engine metrics.
- Three API keys in support-assistant (`mobile-app`, `branch-assistant`, `nightly-eval`) and a week of gateway traffic
  through them, on the simulated clock: `support-qwen` (priority and background) and the seeded `support-chat` endpoint
  (standard), one round every three minutes, 3 to 10 rounds a day; then three calls each to the serverless
  `llama-3.1-8b-instruct` and `qwen2.5-7b-instruct` today. 162 requests, none refused.
- A route `route/support`: for the task `summarise`, `qwen2.5-7b-instruct` then `llama-3.1-8b-instruct`; otherwise
  `support-qwen` then `llama-3.1-8b-instruct`.

Everything else is done on camera: signing in, switching on jailbreak detection and PII masking, the rails test, an
objective for the priority tier, the deployment plans, launching the SFT run `support-faq-sft`, registering the DPO
run's best checkpoint and deploying it as an adapter onto `support-qwen`.

## Script

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | Opening: the reference stack | This is AI Cloud: one platform to train models, serve them, and run the GPU infrastructure underneath. This walk-through follows the reference stack page, layer by layer, and says plainly what is built, what is pinned, and what is still a gap. |
| 0:15 | Stack overview | The page counts fifty-five components. Twenty-six are built in the repository and tested against mocks. Twenty-seven are pinned in GitOps to current releases, but have not run on GPUs. Two are gaps: image models, and the S3 storage adapter. Nothing here has run on GPUs yet, and that is the main gap before go-live. |
| 0:35 | The console, on simulated back ends | The console you'll see runs on simulated back ends in the browser, with sample data for Harbour Bank, a fictitious bank. Training, model replies, GPUs and partner systems are all simulated, and this sign-in list is the development stand-in. |
| 0:50 | Security: the identity column | Identity and security run down the side of every layer. Token checks against Keycloak, the oauth2-proxy session, realms as code, organisation isolation, the audit log and browser hardening are built. Federation to the company's identity provider, secrets and admission policy are pinned charts. |
| 1:09 | Security: the sign-in flow | People sign in through oauth2-proxy, acting as a backend-for-frontend. It redirects to Keycloak with PKCE, and Keycloak federates to the company's identity provider, where MFA and conditional access stay. The token never reaches the browser. It gets only a host-only, HttpOnly session cookie, and unsafe requests also need a CSRF header. Applications use API keys at the gateway instead. |
| 1:35 | Security: the controls | Keycloak realms are written as code in OpenTofu, and operators sign in through a separate realm, with MFA for every operator. Every query is filtered by organisation, with an isolation test for each resource. A nonce-based content security policy, a CORS allow-list, and per-user and per-organisation rate limits harden the browser and the API. Sign-ins, grants, keys, deployments and operator actions are audited. All of this was tested with a local stand-in, not yet against a real Keycloak. |
| 2:06 | Security: roles in the console | In the console, project roles come from groups. ML engineering are developers, while Applications may only call inference and serverless. There is no audit log screen in the console yet; the records are kept in the API's audit tables. |
| 2:20 | Gateway and policy: the layer | Next, the gateway and policy layer. Keys, budgets and rate lanes are built, with Token Factory in the existing operator stack as their system of record. Envoy AI Gateway, the llm-d Router, the NeMo Guardrails service and prompt-safe tracing are pinned charts. |
| 2:37 | Keys, policies and routing | Every key carries its own policy: rate limits, a monthly token budget, and the models it may call. The full key is shown once. Routes give clients one stable model name, and fall back target by target. |
| 2:51 | Guardrails | Guardrails are switched on per project. With jailbreak detection and PII masking on, a prompt that tries to override the instructions is blocked, and the card number in it is masked. Here the rails are simulated; in production they call the NeMo Guardrails service. |
| 3:07 | Latency and goodput | The Latency and goodput section measures each request at the gateway: time to first token, inter-token latency, time per output token, and output speed. Goodput is the share of requests that met both objectives: this week, 75.9 percent, or 202 of 266 requests.. |
| 3:26 | Service-level objectives | Objectives can be set for the project, a service tier, or a single key, and the most specific one applies. Here we give the priority tier five hundred milliseconds to the first token, and twenty between tokens. |
| 3:39 | Inference serving: the layer | Inference serving. The vLLM engine is built, as one chart pinned to v0.35.0. KServe, LeaderWorkerSet for multi-node, KEDA autoscaling and prefix caching are pinned. Speculative decoding, SGLang, prefill-decode disaggregation and expert parallelism are pinned chart options. The last two render, but need an RDMA fabric to run. |
| 4:02 | Wizard: speculative decoding | In the deployment wizard we pick an open model, Qwen 2.5 7B, on the dedicated tier. A dedicated vLLM deployment can turn on speculative decoding: n-gram lookup, an EAGLE-3 draft head, or multi-token prediction. |
| 4:18 | Wizard: the plan | The plan keeps one H200 at the same price, and its note says to measure the acceptance rate before go-live. |
| 4:25 | Wizard: chart 0.3.0 with vLLM v0.35.0 | The review shows what production applies: an Argo CD Application that installs the vllm-endpoint chart, version 0.3.0, with vLLM v0.35.0, and a preview of the objects the chart renders. |
| 4:39 | Wizard: a multi-node plan | A larger model changes the plan. Llama 3.1 405B at BF16 on H100 is too large for one eight-GPU node, so each replica becomes a LeaderWorkerSet of two nodes: tensor parallel eight inside each node, and pipeline parallel two across them. |
| 4:56 | A deployment's time per output token | support-qwen is a running dedicated deployment of the Qwen base. Its time per output token tile reads the engine's own inter-token latency histogram: 17 milliseconds at the median.. Its Kubernetes objects come from the same chart. |
| 5:11 | Models and training: the layer | Models and training. The catalogue with NVIDIA NIM, the MLflow registry, fine-tuning, gated evaluations and quantisation onboarding are built. Image models are a gap. |
| 5:22 | Launch a fine-tune | A fine-tune starts from an objective, a base model and a method. We launch supervised fine-tuning of Qwen 2.5 7B with a LoRA adapter, on the bank's support chats. The cost is estimated from the rate card before launch. |
| 5:36 | A run's measures | A finished preference-tuning run reports its measures: training throughput, model FLOPs utilisation, goodput, DCGM readings and cost. Its MFU is 36.5 percent. Goodput is low because start-up took most of the wall time, and the insight below says so, with the value that triggered it. |
| 5:56 | Compare runs | Compare runs puts the project's runs side by side: tokens per second per GPU, MFU, goodput, and cost per million training tokens. |
| 6:05 | Checkpoints and the evaluation gate | Checkpoints are saved every hundred steps. We register the one with the lowest held-out loss, and its evaluation starts. The run's evaluation passed its benchmark gate against the base, and an LLM judge preferred the tuned answers in 63 percent of 200 prompts, above the 55 percent minimum. |
| 6:24 | Deploy a LoRA checkpoint onto its base | Now we deploy that checkpoint. It is a LoRA adapter, so the form looks for a deployment of its base, and finds support-qwen. The adapter is loaded without a restart. |
| 6:34 | Orchestration and compute: the layers | Orchestration, compute and bare metal. Orgs and roles, SKUs, managed Kubernetes and bare metal are built, and adopt what the existing operator stack already runs. Kueue, Slinky for Slurm, and the GPU Operator are pinned behind their latest releases. |
| 6:51 | Clusters | Under Clusters, platform-lab runs on the shared cluster in its own namespace, with a managed Kubernetes cluster and a Slurm cluster of its own. |
| 6:59 | GPU instances | GPU instances are containers or virtual machines, with whole or fractional GPUs. |
| 7:05 | Bare metal | Teams that want full control order whole bare-metal servers, accept them after burn-in, and boot a hardened, scanned image. |
| 7:13 | GPU utilisation | GPU utilisation shows how busy the held GPUs really are, what idle time costs, and a recommendation for each resource. |
| 7:21 | Quotas and reservations | Quotas cap the organisation's GPUs in each region, and an admin can reserve capacity ahead. |
| 7:27 | Deployment profiles | Three deployment profiles come from one set of manifests. Multi-tenant shared is built: organisation-scoped queries, Kueue quotas, and gateway budgets per key. Single-tenant dedicated adds clusters per project, and a per-tenant control plane with vCluster. Air-gapped uses a generated Zarf package with Harbor mirrors, but the package has not been built or pushed yet. The API's orders record tenancy and connectivity; the console's order form does not offer that choice yet. |
| 7:57 | Usage and billing: the adapters | Usage and billing. Usage comes through the MeteringAdapter, and amounts through the BillingAdapter, from the operator's metering and billing platform. |
| 8:06 | Usage and billing in the console | The console shows what those adapters report: spend, GPU-hours and tokens by day, and each usage line with its SKU and price. It never counts tokens or prices anything itself. |
| 8:18 | What is still open | What is still open, in order. First, a run on real H100 and H200 GPUs. Then the remaining pins: the GPU Operator, Kueue, Slinky and the llm-d Router. Then sign-in against a real Keycloak and the customer's identity provider, with SCIM. Then building the Zarf package into Harbor. Then prefill-decode disaggregation and expert parallelism on an RDMA fabric. And last, image models and the S3 storage adapter. |
| 8:47 | Close | That is AI Cloud today: the control plane and console built and tested against mocks, the GitOps layer pinned to current releases, and a first run on GPUs as the next step. |

## Not shown, and why

- **An audit log screen.** The console has none; audit records are written to the API's audit tables (sign-in and
  sign-out, grants, keys, deployments, operator actions), so the security section narrates over the stack page.
- **Real Keycloak sign-in, oauth2-proxy and the nonce CSP.** The in-browser build uses the development sign-in list
  (mock mode only) and has no proxy in front of it; the sign-in flow is shown on the stack page's diagram, and the
  narration says the flow was tested with a local stand-in, not yet against a real Keycloak.
- **Tenancy and connectivity in an order form.** The API's orders record `tenancy` (shared or dedicated) and
  `connectivity` (connected or air-gapped), but the console's order form does not offer the choice, so deployment
  profiles are narrated over the stack page's profiles section.
- **Creating the speculative-decoding and 405B deployments.** The wizard plans and renders them, but an open model must
  be registered in the model registry before a dedicated deployment is created from it, so both stop at the review
  step. `support-qwen`, created off camera from the catalogue version, stands for a running deployment.
- **Anything on GPUs.** Nothing in the stack has run on GPUs yet; every console number comes from the simulated back
  ends.
- **Image models, the S3 adapter, P/D disaggregation and expert parallelism running.** They are gaps or only render;
  the close lists them as open.

## Checks

- Sync at two scene boundaries: the stack still for "Security: the identity column" starts fading in at 0:50.6 and the
  narration starts at 0:50.8; for "Orchestration and compute" at 6:34.5 and 6:34.7; also checked for "What is still
  open" (8:18.1 and 8:18.3).
- A frame every 20 seconds: no blank page, error, spinner or overflow.
- The LoRA deploy form found `support-qwen (support-assistant/support-qwen)` as the deployment of the base, and the
  adapter `ft-210cf1-s200` loaded.
