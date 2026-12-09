# Training, inference platform and virtual cloud: script

`training-inference-cloud.mp4` (6 minutes 50 seconds, 1440x900) shows the console's training and inference
capabilities, organised under the programme's two product lines: the **inference platform** (Project A: model library,
deployment tiers, autoscaling, multi-LoRA, the AI gateway, guardrails, playground, token economics) and the **virtual
cloud** (Project C, "Platform" in `docs/PROGRAMME-STATUS.md`: managed Kubernetes and Slurm clusters, GPU instances with
fractional GPUs, bare metal, GPU utilisation, quotas and reservations, regions and sovereignty, marketplace, confidential
AI), with **training** (fine-tuning, evaluation, weights import, training templates and queues) as the bridge between
them. It was recorded against the in-browser build (`web/artifact/dist`), the same build the published console shows:
the API runs in the browser on simulated back ends, so training, model replies, GPUs, clusters and partner systems are
all simulated, and the data is the build's Harbour Bank sample (a fictitious bank; projects support-assistant,
platform-lab and risk-models). Before recording, through the API and off camera: three API keys sent a week of gateway
traffic (four models, priority, standard and background tiers); a dedicated endpoint `support-qwen` was started on the
Qwen 2.5 7B base; the seeded DPO run's evaluated version (gate passed) was approved; and `lab-k8s` was upgraded from
1.32 to 1.33. Everything else is done on camera. The voice is generated offline with Piper (en_US lessac voice).

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | Sign in | This is AI Cloud, one console for training models, serving them, and renting the GPU infrastructure underneath. Everything here runs on simulated back ends in the browser, with sample data for Harbour Bank, a fictitious bank. The administrator signs in. |
| 0:16 | Home and the Guide | Home asks what you want to do and offers five journeys. Each step is worked out from what the project already has, and the Guide on the right shows the next best step. We'll look at training first, then the inference platform, then the virtual cloud. |
| 0:31 | Training: fine-tune objectives | Training starts under Fine-tune. A new fine-tune offers six objectives: supervised fine-tuning, preference tuning with DPO, reinforcement fine-tuning with GRPO, distillation from a larger teacher, continued pre-training, and vision-language tuning. Each card lists the data it needs and the base models it supports. |
| 0:51 | GRPO with graders | Reinforcement fine-tuning scores the model's answers with graders instead of written examples, such as an exact match, a JSON schema or an LLM judge. QLoRA is disabled for it, and the reason is shown. |
| 1:04 | Method, preset and estimate | Back on DPO. The method decides which weights change: a LoRA adapter, QLoRA on a four-bit base, or every parameter. Presets are sized for the base model, and the estimate is priced from the rate card before anything is launched. |
| 1:20 | A finished DPO run | Here is a finished DPO run on the Qwen 2.5 7B base. Each measure has its own chart: loss with held-out loss, reward margin, preference accuracy, learning rate, gradient norm and throughput. |
| 1:33 | Checkpoints and evaluation | Checkpoints are saved every hundred steps. We register the one with the lowest held-out loss as a model version. The evaluation shows the benchmark gate passed against the base, and an LLM judge preferred the tuned answers on 69 percent of two hundred prompts. |
| 1:49 | A GRPO run in progress | A reinforcement run is still training. Its mean reward climbs while the KL distance to the reference model stays small, and it can be cancelled at any time. |
| 1:59 | Evaluate and promote | Under Evaluate, each fine-tune moves through training, registering, evaluating and ready to promote. Promotion needs the benchmark gate to pass and the judge's win rate to reach its minimum. |
| 2:10 | Import weights | Weights trained elsewhere come in through Import weights: safetensors only, each file's hash pinned, and a licence required. This upload was refused because it held a pickle file, so nothing was registered. The adapter from a pinned public commit passed all six checks. |
| 2:27 | Training templates and queues | Larger jobs use training templates: PyTorch DDP, FSDP or Ray Train on Kubeflow. Kueue admits each job when the project's GPU quota has room, higher priority first. |
| 2:40 | Inference: model library | Now the inference platform. The model library brings together serverless models with their price per million tokens, NVIDIA NIM microservices, open models, and the bank's own fine-tunes, each ready to try or deploy. |
| 2:54 | Deployment tiers | The deployment wizard offers four tiers: serverless, billed per token; dedicated GPUs with vLLM or NIM; a shared llm-d fleet for many models; or self-managed on bare metal. |
| 3:07 | Dedicated plan on H200 | We choose Dedicated and ask for a plan. It recommends one H200 GPU and a single replica, prices it from the rate card, and renders the Kubernetes objects it will create. |
| 3:20 | Autoscaling | On the deployment's own page we set autoscaling: down to zero replicas when idle, and up to three under load. |
| 3:27 | Multi-LoRA | Fine-tuned adapters share one base deployment. We load the approved DPO adapter onto support-qwen, a dedicated deployment of its Qwen base, without a restart. The gateway can now call the adapter by name. |
| 3:41 | AI gateway overview | Every request goes through the AI gateway, one endpoint in front of every deployment. Its overview shows a week of requests, tokens, latency, time to first token and cache hit rate, by tier, model and key. |
| 3:55 | Keys, policies and service tiers | Keys carry policies: rate limits, monthly token budgets and approved models. Service tiers decide who is served first under load: priority, standard, background and batch, each at its own price. |
| 4:08 | Routing and fallback | Routes give clients one stable model name and fall back target by target, so the models behind it can change without a client release. |
| 4:17 | Guardrails | NeMo Guardrails protect the endpoint. With jailbreak detection and PII masking switched on, a prompt that tries to override the instructions is blocked, and the card number in it is masked. |
| 4:29 | Playground: base against the bank's deployment | In the playground, Compare sends one prompt to two models through the gateway: the serverless Llama base, and support-chat, the bank's own deployment, where its fine-tuned version runs as a canary. Latency and tokens are shown for each reply. |
| 4:44 | Token economics | GPU utilisation turns this into token economics: tokens per GPU-hour, and the cost per million tokens next to the serverless price of the same tokens. At this low traffic the dedicated GPU costs more per token than serverless, and the table says so. |
| 5:00 | Virtual cloud: clusters | Now the virtual cloud. Under Clusters, platform-lab runs on the shared cluster in its own namespace, and has two managed clusters of its own, one Kubernetes and one Slurm. |
| 5:10 | Scale, upgrade, roll back, fail over | Manage opens a cluster's sheet. lab-k8s was upgraded to 1.33 earlier, so roll back is available, and it can fail over to Melbourne. Here we scale it to two nodes. |
| 5:22 | GPU instances and VMs | GPU instances are containers or VMs with whole or fractional GPUs. Risk-models already has a VM with half an H100. We launch a container with a quarter of one. |
| 5:34 | Bare metal | Teams that want full control order whole bare-metal servers. This H200 server was accepted after burn-in, sits on the bank's private network overlay, and boots a hardened, scanned image. |
| 5:45 | GPU utilisation | GPU utilisation shows how busy the held GPUs really are and what idle time costs, with a recommendation for each resource: a health check, a rightsize, or a release. |
| 5:57 | Quotas and reservations | Capacity shows the organisation's GPU quota and what it holds in each region. An admin can reserve capacity ahead: here, eight H200 GPUs for three months. |
| 6:08 | Regions and sovereignty | Sydney and Melbourne are eligible for sovereign workloads. Making the project sovereign keeps its data and control plane in Australia, and an evidence record checks every running resource against that policy. |
| 6:21 | Marketplace and confidential AI | The marketplace adds partner blueprints, billed monthly. Confidential AI, with GPU enclaves and attestation, is in the plan but shows as not available until the platform turns it on. |
| 6:33 | Usage and billing | Finally, Usage and billing shows spend, GPU-hours and tokens by day, priced from the rate card, for serving and training alike. |
| 6:42 | Close | Training, the inference platform and the virtual cloud, in one console: from the first dataset to the GPUs underneath. |
