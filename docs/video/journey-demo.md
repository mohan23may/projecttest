# Journey demo: script

`journey-demo.mp4` (about 5 minutes, 1440x900) follows Harbour Bank through the redesigned console: the journeys on
Home, fine-tuning, the deployment wizard and its four tiers, the AI gateway (overview, keys and policies, service tiers,
guardrails), the playground, the model library, an llm-d shared fleet, bare metal, workloads and usage. It runs against
the API in mock mode (`AUTH_MODE=mock`, mock adapters): training, model replies, GPUs and partner systems are
simulated, and two weeks of gateway traffic (three API keys, several models, priority, standard and background tiers,
two refused requests) and an older `faq-bot` deployment were loaded through the API before the gateway part. The voice
is generated offline with Piper (en_US lessac voice). The steps match `docs/TEST-SCENARIO.md` section D3.

| Starts at | Step | Narration |
|---|---|---|
| 0:01 | Sign in | This is AI Cloud, a GPU cloud for building and serving AI. We'll follow Harbour Bank, which wants a support assistant for its customers. The administrator signs in. |
| 0:11 | Create the project | They create a project for the assistant. A project holds its data, models, deployments and spend, with its own GPU quota. |
| 0:20 | Home and the Guide | Home asks what you want to do, and offers five journeys. Each step is worked out from what the project already has, and the Guide on the right always shows the next best step. |
| 0:32 | Fine-tune: upload data | We start with Fine-tune on my data. First, upload the bank's support chats: forty-eight examples about cards, transfers and fees. The console checks the format and counts the rows; it does not keep the chat text. |
| 0:46 | Fine-tune: train | Next, pick a base model and train. We choose Qwen 2.5 with a LoRA adapter, which is quick and cheap, on GPUs from the project's quota. |
| 1:05 | Evaluate and approve | Before anyone uses it, the new version is evaluated against the base model and approved. The journey ticks each step as it is done. |
| 1:22 | Deployment tiers | The journey now hands over to I have a trained model. The deployment wizard offers four tiers: serverless, billed per token; a dedicated vLLM or NIM endpoint; a shared llm-d fleet for many models; or the bank's own bare-metal servers. |
| 1:41 | Plan and autoscaling | We choose Dedicated and describe the load. The planner recommends one H200 GPU and a single replica, prices it from the rate card, and shows the Kubernetes objects it will create. On the deployment's page we set autoscaling, down to zero when idle. |
| 2:05 | AI gateway overview | Every request goes through the AI gateway: one OpenAI- and Anthropic-compatible endpoint in front of every deployment. Its overview shows requests, tokens, latency, cache hit rate and refusals, by day, model and key. |
| 2:23 | Keys, policies and service tiers | Keys carry their own policies: rate limits, monthly token budgets and approved models. Service tiers decide who is served first under load, Priority, Standard, Background and Batch, and reserved throughput guarantees capacity. |
| 2:44 | Guardrails | NeMo Guardrails protect the assistant. With jailbreak detection, content safety, banking-only topics and masking of personal data switched on, a card number in a prompt is masked and an attempt to override the instructions is blocked. |
| 3:07 | Playground | In the playground we chat with the model through the gateway, and see tokens, time to first token and latency for each reply. View code gives the same call in curl, Python or JavaScript, and Compare runs two models side by side. |
| 3:27 | Model library | The model library brings together serverless models with their prices per million tokens, NVIDIA NIM microservices by task, open models and the bank's own, each ready to try or deploy. |
| 3:40 | Scale on llm-d | To scale, we deploy Llama 3.3 70B on a shared llm-d fleet. The plan adds an InferencePool with KV-cache-aware routing and a priority objective, so several teams share the GPUs fairly. |
| 4:01 | Bare metal, self-managed tier | Teams that want full control take the I need GPUs journey: order whole bare-metal servers, accept them after burn-in, and run the self-managed tier with the manifests the console renders. |
| 4:32 | Workloads | Training at scale runs on managed Slurm, Kubernetes jobs and notebooks, under Workloads. |
| 4:41 | Usage and billing | Finally, Usage and billing shows spend, GPU-hours and tokens by day and by model, priced from the rate card and reconciled with the invoice. From data to a protected, right-sized deployment, every step is guided. |
