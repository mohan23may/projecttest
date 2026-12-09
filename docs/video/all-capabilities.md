# All capabilities: script

`all-capabilities.mp4` (1440x900, H.264 at CRF 28 with AAC 192 kbit/s, 48 kHz) walks every capability of the AI Cloud
console, one action at a time, on the in-browser build with its simulated back ends and the Harbour Bank sample (a
fictitious bank). The narration says plainly that the back ends are simulated. The order follows the idea set out in the
opening: start from what the projects in the pipeline will need (chapter F, predictability), then show each layer that
delivers it: compute and bare metal (A), training (B), inference (C), tokens and the gateway (D), insights (E), then the
platform assistant (G) and the close (H).

**Status: chapter F is a slot.** The pipeline forecast it is meant to show is being built separately. Every other
chapter is recorded, narrated and checked. This cut, without F, runs 16 minutes 12 seconds and is
46.8 MB. The mp4 is not committed yet; it is committed once F is inserted (see *Inserting chapter F*). The timestamps
below are for the cut without F; every timestamp after the opening moves by F's length once F is in.

## Chapters

| Starts at | Chapter | Sub-chapters (start) |
|---|---|---|
| 0:00 | Opening: Sign-in, roles and projects | Sign-in and the simulated back end (0:00), Application user (0:18), Developer (0:29), Admin and the organisation quota (0:39), Project GPU quotas (0:46), Ask the assistant (0:53), New project (1:01), Project home (1:15), Journeys (1:20), Guide (1:31) |
| (slot) | F. Predictability | Not recorded yet: goes here, between the opening and A. See *Inserting chapter F*. |
| 1:44 | A. Compute and bare metal | Bare metal (1:44), Order servers (1:57), Signed acceptance (2:05), GPU instance (2:13), Managed Kubernetes (2:23), Managed Slurm (2:34), Batch job (2:45), Training templates (2:52), Queues (2:58), Workspaces (3:09), Confidential AI (3:18) |
| 3:28 | B. Training (LLMOps) | Datasets (3:28), Add a dataset (3:38), Upload (3:44), Validated (3:53), Retrieval collections (3:58), Ingest (4:06), Search (4:10), Fine-tunes (4:22), Objectives (4:31), Base model and method (4:41), Estimate (4:51), Launch (5:05), Measures (5:11), Where the time went (5:29), Training curves (5:40), Checkpoints (5:46), Evaluation (5:54), TrainJob manifest (6:08), Compare runs (6:13), Promote (6:21), Model registry (6:27), Bring your own model (6:33), Import refused (6:39) |
| 6:52 | C. Inference with vLLM and llm-d | Model library (6:52), Model card (7:05), Choose a tier (7:17), Plan with speculative decoding (7:31), Plan notes (7:47), Review: chart and engine (7:58), Rendered manifests (8:13), Create (8:19), Shared fleet with llm-d (8:23), Deployment detail (8:44), Scale to zero (8:55), ScaledObject (9:04), LoRA adapters (9:08), Canary and promote (9:16) |
| 9:24 | D. Tokenisation: serverless tokens and the gateway | Serverless models (9:24), Reserved throughput (9:32), Playground key (9:42), Chat (9:46), View code (9:57), Compare two models (10:02), API keys (10:08), Key policy (10:17), What the gateway refuses (10:27), Routing with fallback (10:34), Guardrails (10:48), Test: masking (10:56), Test: blocked (11:01), Usage per model and key (11:07), Tokens from metering (11:13) |
| 11:24 | E. Insights | Gateway traffic (11:24), Latency and goodput (11:38), Service-level objectives (11:55), GPU utilisation (12:09), Recommendations (12:22), One resource (12:28), Usage and billing (12:33), Spend by SKU (12:42), Invoice check (12:48), Daily reconciliation (13:01), Budget and roles (13:08), Observability and security (13:15), Operator fleet (13:24), By pool and tenant (13:36), Weekly report (13:41), Data centre (13:46) |
| 13:57 | G. The platform assistant, end to end | Plan from a request (13:57), Steps and what is worth knowing (14:09), Options for step 1 (14:19), Go to step (14:29), Commit (14:37), Capacity rule (14:46), Bring the data in (15:13), Check the upload (15:26), Ask why (15:33), Reads only (15:44) |
| 15:54 | H. Close: safety model and what is simulated | Sign-in and safety (15:54), What is simulated (16:01) |

Each chapter opens on a full-screen title card ("Chapter A", its title, "simulated back ends") for about 3 seconds, and
carries a caption at the bottom right with its letter and title throughout.

## Set-up

- Build: `web/artifact/dist` from `bfb216c`, served with `python3 -m http.server 8790` from that directory. The API runs in
  the browser at `https://api.cloud.example`; the harness reads facts through it with `Bearer dev:admin@harbourbank.test`.
- Harness: `docs/video/all-capabilities/`. `rec.cjs <chapter>` records one chapter in a fresh browser (Playwright,
  1440x900, a drawn cursor that shrinks on every press). Each chapter is a fresh page load, so the sample data is as the
  build seeds it at the start of every chapter. `ch/<chapter>.cjs` holds the actions per scene; `scenes.py` holds the
  narration and writes `scenes.json`.
- Determinism: the page clock is fixed at 9 Dec 2026, 11:30 am (Playwright fixed time; timers keep running), and
  `Math.random`, `crypto.getRandomValues` and `crypto.randomUUID` are seeded, so the sample numbers are the same on every
  run. Chapter A moves the fixed clock 30 minutes on before it starts, so the seeded cluster lab-k8s has finished
  provisioning (with the clock frozen at load it stays provisioning, and Slurm and the queues refuse it).
- Facts: every number and label the narration reads was read from the screen or the in-page API in a test run
  (`rec.cjs <chapter> --test`, which logs them and screenshots each scene) and again during the recording, and matched.
  The playground chat's time to first token and total time are measured live in the browser and differ between runs
  (35 and 317 ms in one, 106 and 425 ms in another), so the narration does not read them.
- Everything is done on camera: signing in as each role, creating fraud-lab, ordering train-pool and verifying its
  acceptance signature, launching analysis-gpu, creating train-k8s and hpc, submitting risk-sim, running ddp-pretrain,
  starting analyst-notebook, uploading card-disputes (64 fictitious chats, `files/card-disputes.jsonl`), ingesting and
  searching a note, launching support-sft-v2, registering a checkpoint, promoting support-tone-dpo, a refused import
  (`files/pytorch_model.bin`, 4 kB of random bytes, and `files/config.json`), creating chat-small, scaling it, loading
  an adapter, promoting a canary, reserving throughput, chatting, creating the mobile-app key and its policy, a route,
  guardrails and two tests, setting a priority-tier objective, the operator key, the DCIM sync, and in G the sovereign
  commit, the upload check (cancelled) and a question.

## Audio

- Voice: Piper (en_US lessac voice, high-quality model) through its Python API with `normalize_audio=False`, one gain per
  clip to a -6 dBFS peak (`tts.py`; set `PIPER_VOICE` to the model file). Loudest clip: -6.02 dBFS.
- Per chapter (`mux_ch.py`): each clip resampled with soxr to 48 kHz, 70 Hz high-pass, placed at its scene's start.
  No clip is sped up: the largest tempo is 1.00 (the limit is 1.04), because every scene waits for its clip to finish.
- Whole film (`assemble.py`): the chapter videos are joined by stream copy, the voice tracks concatenated, then a
  two-pass loudnorm to -16 LUFS / -1.5 dBTP, AAC 192 kbit/s at 48 kHz. A peak limiter (`alimiter`, ceiling 0.32, 5 ms
  attack) sits before loudnorm. Without it, the speech's peak-to-loudness ratio (18.4 dB) is too large for a linear
  gain to reach -16 LUFS under -1.5 dBTP, and loudnorm quietly falls back to dynamic mode. With it, the second pass
  reports `linear`.

## Checks

| Check | Result |
|---|---|
| Integrated loudness (ebur128) | -16.0 LUFS |
| True peak (ebur128) | -4.7 dBTP (below -1) |
| Loudness range | 3.7 LU |
| Loudest source clip | -6.02 dBFS (none above -6) |
| loudnorm second pass | linear, -15.97 LUFS, -2.01 dBTP |
| Largest speed-up | none (tempo 1.00 everywhere) |
| Video | 1440x900, H.264 CRF 28, 25 fps; 972.96 s, audio 972.96 s |
| Size | 46.8 MB |
| Frames | checked at least every 20 s over the whole film, and every 7 to 10 s per chapter |
| Sync | all 116 presses fall inside their own scene; frames at key presses (for example Verify signature at 2:09 and Make project sovereign at 14:38) show the cursor on the button as the narration names it |
| Errors | none: no scene threw, no locator was missing, no fact mismatched |

## Not shown, and why

- **Chapter F, predictability** (capacity, regions, sovereignty, quotas, planner sizing, cost review and the pipeline
  forecast): kept for its own chapter once the forecast feature is merged. The organisation quota (12 of 72
  unallocated) is shown in the opening, and the assistant's sovereign commit and capacity rule in G.
- **P/D disaggregation and expert parallel**: they exist only in chart values files, untested on hardware, and the
  console does not offer them, so they are not claimed. Speculative decoding (EAGLE-3) and the llm-d shared tier are
  shown because the wizard offers them and the review renders them.
- **Deploying an open model straight from the library**: Create refuses it with `register_first` (register the
  version first), so the dedicated deployment uses a registered version of our own.
- **Audit log and tracing**: there is no audit log or observability screen in this build; Observability and
  Security and audit appear only as project services, and the narration says so.
- **Confidential AI**: shown as "not available yet" (it waits on a partner), as the console says.
- **The playground's measured latency**: shown on screen but not read out, because it varies per run.

## Product observations (not fixed here)

- The managed clusters table has no status column, so a cluster that is still provisioning looks ready; Queues and
  Templates then show a red `cluster_not_ready` box.
- A training template run with the defaults runs on 2 × H200 and the queue admits 2 GPUs, while the form's hints say
  "Default 2" nodes and "Default 8" GPUs per node.
- Deploying an approved open model from the library or the wizard fails at Create with `register_first`, only after
  the whole wizard has been filled in.
- The invoice check shows a difference of USD 3.75 for 7,089.76 against 7,086.02 (3.74 rounded), and says
  "mismatch" while the daily reconciliation for the same project says "reconciled".
- A brand-new project (fraud-lab) shows "I need GPUs" as complete with no resources of its own, and the Guide's next
  best step ("I have a trained model") does not follow the journey being viewed.
- A training run's measures (seeded) change on each page load.
- Token economics shows the support-chat endpoint at a very high cost per million tokens (USD 668,181.82), consistent
  with almost no traffic on a dedicated GPU, but alarming without a note.

## Inserting chapter F

The chapters are recorded, voiced and muxed one at a time, so F is added without re-recording the rest. In
`docs/video/all-capabilities/`, with the build served on port 8790:

1. Write `ch/f.cjs` (same shape as `ch/a2.cjs`: a `prep` and one function per scene) and add the scenes to `S["f"]` in
   `scenes.py`, then put `"f"` after `"open"` in `ORDER`. Set the card in `chapters.json` (`"f": {"n": "F", "title":
   "Predictability"}`; the placeholder title is there now).
2. `python3 scenes.py`, then `PIPER_VOICE=<model> <piper venv>/bin/python tts.py f` (voices only F's clips; the others
   are cached).
3. `node rec.cjs f --test`, check the log for `ERR`, `MISMATCH` and `missing` and the screenshots in `test/f/`; then
   `node rec.cjs f`.
4. `python3 mux_ch.py f` (fails if any clip would need more than 4% speed-up).
5. `python3 assemble.py ../all-capabilities.mp4 open f a2 b c d e g h` (re-runs the two-pass loudnorm over the whole
   film and writes `../all-capabilities.mp4.chapters.json` with every chapter, scene and press time).
6. Update the timestamps here from that JSON, re-run the checks (ebur128, frames every 20 s, presses), and commit
   the mp4.

The recorded chapters (`chapters/<ch>.mp4`, `.wav` and `.json`) and the voice clips (`audio/`) are not in the repository
(they are build output, listed in `.gitignore`). Copy them into this folder from the machine that recorded them, or
rebuild them: `tts.py`, then steps 3 and 4 for each of `open a2 b c d e g h` (about 25 minutes in all).

## Script

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | **Opening: Sign-in, roles and projects** (title card) | |
| 0:00 | Sign-in and the simulated back end | This is the AI Cloud console. Every back end in this recording is simulated in the browser, with sample data for a fictitious bank, Harbour Bank. We start from what the projects in the pipeline will need, then show each layer that delivers it. Development sign-in offers one user per role. |
| 0:18 | Application user | An application user sees only what that role needs: the model registry, deployments, the gateway, the playground and the operate pages. No data, fine-tuning or compute. |
| 0:29 | Developer | Sign out, and sign in as a developer. Build and compute appear: data, fine-tune, evaluate, bare metal, clusters and workloads. |
| 0:39 | Admin and the organisation quota | The admin sees every project. The heading reads 12 of 72 GPUs unallocated across the organisation. |
| 0:46 | Project GPU quotas | Each project has its own GPU quota, and together they can never hold more than the organisation's 72. |
| 0:53 | Ask the assistant | Ask the assistant takes a plain request and plans the steps in the project you pick. We come back to it near the end. |
| 1:01 | New project | A new project, fraud-lab, with a quota of 4 GPUs. Services are switched on per project. With bare metal, confidential AI, managed Slurm and workspaces turned off, 9 of the 13 in the plan remain. |
| 1:15 | Project home | Create, and the project opens on its home page, which asks what you want to do. |
| 1:20 | Journeys | Journeys are worked out from what already exists in the project. Fine-tune on my data shows 0 of 5 steps done. Upload your data comes first, and the later steps wait for it. |
| 1:31 | Guide | The Guide panel keeps a next best step and the journey in progress beside every page. From here on, we start with what the projects in the pipeline will need, then each layer that delivers it. |
| 1:44 | **A. Compute and bare metal** (title card) | |
| 1:44 | Bare metal | Chapter A: compute and bare metal, the first layer that delivers capacity. Bare metal is whole GPU servers on your own network overlay, with hardened images, billed per node-hour from acceptance. |
| 1:57 | Order servers | We order one H100 node of eight GPUs, called train-pool, with a hardened image. The allocation opens straight away. |
| 2:05 | Signed acceptance | Billing starts only after acceptance. The acceptance report is signed, and Verify signature confirms it: signature valid. |
| 2:13 | GPU instance | For smaller work, GPU instances offer whole or fractional GPUs. analysis-gpu takes half an H100, at 2.75 dollars per GPU-hour. |
| 2:23 | Managed Kubernetes | Managed Kubernetes clusters come from the catalogue's shapes. train-k8s uses the small H200 shape, one node of eight GPUs, in the Sydney region, on Kubernetes 1.32. |
| 2:34 | Managed Slurm | Slurm runs on your Kubernetes capacity, with a login node and a shared filesystem. The cluster hpc on lab-k8s is ready, with one node of eight H200 GPUs. |
| 2:45 | Batch job | A batch script goes in as risk-sim, and waits in the queue as pending. |
| 2:52 | Training templates | Training templates start a ready-made job. ddp-pretrain is running, on two H200 GPUs. |
| 2:58 | Queues | Kueue admits jobs when the project's GPU quota has room, higher priority first. The queue shows 2 GPUs admitted of 24, and the Kueue manifests behind it. |
| 3:09 | Workspaces | Workspaces are JupyterLab servers. analyst-notebook runs on a one-GPU profile, which counts against the quota while it runs. |
| 3:18 | Confidential AI | Confidential AI, GPU enclaves with attestation, is in the plan but shows as not available yet. The console says so rather than pretending. |
| 3:28 | **B. Training (LLMOps)** (title card) | |
| 3:28 | Datasets | Chapter B: training. In the support-assistant project, Data holds the training datasets. Validation keeps counts and line numbers, never content. |
| 3:38 | Add a dataset | A dataset can be registered from the project's object storage prefix, or uploaded as a file. |
| 3:44 | Upload | We upload card-disputes, 64 chats, classified confidential. |
| 3:53 | Validated | Validation reports it ready: 64 training examples. |
| 3:58 | Retrieval collections | Retrieval collections chunk, embed and store documents per project, for retrieval-augmented generation. Here is card-policies. |
| 4:06 | Ingest | We ingest a short policy note. |
| 4:10 | Search | Then search: how long does an international transfer take? The note comes back with a score of 0.040: transfers cost 10 dollars and most arrive in 1 to 3 business days. |
| 4:22 | Fine-tunes | Fine-tune lists the project's runs: a reinforcement run still training, a QLoRA run ready to promote, and a preference-tuning run. |
| 4:31 | Objectives | A new fine-tune starts from the objective: supervised fine-tuning, preference tuning, reinforcement fine-tuning, distillation, continued pre-training or vision-language. |
| 4:41 | Base model and method | Then the base model and the method: LoRA, QLoRA or full parameter, and the training dataset. |
| 4:51 | Estimate | Before launch, the estimate: 58 cents, for 0.17 GPU-hours of H200 training at 3.50 dollars each, about 12 steps over 57 training rows. Prices come from the billing rate card. |
| 5:05 | Launch | Launch, and support-sft-v2 is queued as a training job. |
| 5:11 | Measures | A finished 70-billion-parameter QLoRA run shows its measures: 831.6 tokens per second, model FLOPs utilisation of 23.7 percent, 234.8 of 989 teraflops, and a goodput of 10 percent, 71 seconds productive out of 11 minutes. |
| 5:29 | Where the time went | Where the time went explains the low goodput: start-up and checkpoints took most of the wall time. The formulas are on the page, and the insights flag the low utilisation. |
| 5:40 | Training curves | The preference-tuning run shows its training curves: reward margin and preference accuracy. |
| 5:46 | Checkpoints | Its checkpoints carry the held-out loss. Step 200 has the lowest, 0.3799, and we register it. |
| 5:54 | Evaluation | Evaluation gates promotion. The benchmark gate passed, and the judge win rate is 62 percent over 200 prompts: 115 wins, 16 ties and 69 for the base model, against a minimum of 55. |
| 6:08 | TrainJob manifest | Every run has its manifest: a TrainJob, labelled for the Kueue queue. |
| 6:13 | Compare runs | Compare runs puts them side by side. By model FLOPs utilisation, the preference-tuning run leads at 33.6 percent. |
| 6:21 | Promote | Fine-tune and promote: support-tone-dpo has passed its gates, so we promote it. |
| 6:27 | Model registry | The registry keeps its versions: version 1 live, and the new version 2 as a candidate. |
| 6:33 | Bring your own model | You can also bring your own weights. Each import runs its checks; this one passed all six. |
| 6:39 | Import refused | We try to import a pickle file with a config. The console hashes both files, then refuses the import: the file type and safetensors header checks fail. Only safetensors weights are accepted. |
| 6:52 | **C. Inference with vLLM and llm-d** (title card) | |
| 6:52 | Model library | Chapter C: inference with vLLM and llm-d. The model library holds 32 models: 7 serverless, 20 NIM microservices, 10 open models and 5 of your own. |
| 7:05 | Model card | A model card gives the prices, context length, licence, and the ways to serve it: serverless, dedicated, the llm-d shared fleet, or self-managed on bare metal. |
| 7:17 | Choose a tier | New deployment. We pick one of our own registered versions, then the tier: serverless, dedicated, shared fleet or bare metal. |
| 7:31 | Plan with speculative decoding | Dedicated, with speculative decoding through an EAGLE-3 draft head. The plan recommends one H200, tensor parallel 1, one replica, for 2,555 dollars a month at 3.50 dollars per GPU-hour, on the vLLM engine. |
| 7:47 | Plan notes | The notes explain the choice: a single tenant, and speculative decoding lowers time per output token when drafts are accepted, on the same GPUs and price. |
| 7:58 | Review: chart and engine | Review names what will be applied: the vllm-endpoint chart, version 0.3.0, with vLLM v0.35.0, applied by an Argo CD Application. The values tab shows the settings. |
| 8:13 | Rendered manifests | The rendered Deployment carries the speculative decoding configuration on the vLLM command line. |
| 8:19 | Create | We name it chat-small and create it. |
| 8:23 | Shared fleet with llm-d | On the shared fleet tier, llm-d routes requests by prefix cache and load. The review renders the InferencePool, the InferenceObjective and the Helm release that apply it. |
| 8:44 | Deployment detail | chat-small is ready. With no traffic yet, time to first token shows a dash; time per output token reads 16 milliseconds at the median, 27 at p95. |
| 8:55 | Scale to zero | Autoscaling: scale to zero, with a maximum of two replicas. Saved, it reads replicas 0 to 2, and holds no GPUs when idle. |
| 9:04 | ScaledObject | Scaling is rendered as a KEDA ScaledObject. |
| 9:08 | LoRA adapters | Many fine-tuned adapters can share one base deployment. We load support-tone onto support-chat, and it shows as loaded. |
| 9:16 | Canary and promote | Endpoints carry the traffic split. support-chat runs a 10 percent canary; Promote moves it to 100 percent stable. |
| 9:24 | **D. Tokenisation: serverless tokens and the gateway** (title card) | |
| 9:24 | Serverless models | Chapter D: tokenisation, serverless tokens and the gateway. Serverless models are shared-pool models, billed per token. |
| 9:32 | Reserved throughput | Reserved throughput holds tokens per minute: here, 5,000 tokens a minute, priced per thousand tokens per minute per hour. The API tabs show how to call it. |
| 9:42 | Playground key | The playground makes a key for this tab only. |
| 9:46 | Chat | We ask what fees apply to an international transfer. The reply streams, with its time to first token and total time measured on the page. Prompts and replies are not stored. |
| 9:57 | View code | View code gives the same call to copy. |
| 10:02 | Compare two models | Compare sends one prompt to two models at once, with the same parameters, and marks the faster. |
| 10:08 | API keys | API keys. We create one for a mobile app. The secret is shown once; the console keeps only the last four characters. |
| 10:17 | Key policy | Its policy is tighter than the project's: 120 requests and 50,000 tokens a minute, a budget of 2 million tokens a month, and two approved models. |
| 10:27 | What the gateway refuses | The gateway refuses what the policy does not allow, for example when the token budget is used up, or a model is not approved. |
| 10:34 | Routing with fallback | A route picks a model by rule. Route support sends summarising tasks to a cheaper model under 0.3 dollars per million output tokens, with a fallback; anything else goes to support-chat, falling back to a larger model. |
| 10:48 | Guardrails | Guardrails: jailbreak detection, and masking personal data on the way in and out. Saved, 3 of 6 rails are on. |
| 10:56 | Test: masking | A test prompt with a card number and an email is allowed, with both masked. |
| 11:01 | Test: blocked | A prompt that tries to override the model's instructions is blocked by jailbreak detection. |
| 11:07 | Usage per model and key | The gateway's usage shows the top models and the top keys, so you see which applications send the tokens. |
| 11:13 | Tokens from metering | On Usage and billing, tokens by model come from the metering adapter and the amounts from the billing adapter. The console does not count tokens or set prices itself. |
| 11:24 | **E. Insights** (title card) | |
| 11:24 | Gateway traffic | Chapter E: insights. Gateway traffic: 116 requests, a cache hit rate of 94.6 percent of prompt tokens, and a 46 millisecond time to first token at the median. |
| 11:38 | Latency and goodput | Latency and goodput. 91 of 116 requests met their objectives, a goodput of 78.5 percent. Time to first token is 73 milliseconds at p95; inter-token latency is 19 at p95, against an objective of 11. |
| 11:55 | Service-level objectives | Objectives can be set per key or per tier. We set the priority tier to 500 milliseconds to first token and 30 between tokens. Goodput rises to 79.3 percent, 92 of 116. |
| 12:09 | GPU utilisation | GPU utilisation in risk-models: 16.5 GPUs held, 51.8 percent busy, 6,498 dollars of cost, of which 3,199 is idle. |
| 12:22 | Recommendations | Each resource gets a recommendation: a health check, rightsizing, or release. |
| 12:28 | One resource | analyst-notebook was busy only 0.7 of 24 GPU-hours. |
| 12:33 | Usage and billing | Usage and billing for support-assistant: 588.02 dollars over 7 days, with every chart also available as a table. |
| 12:42 | Spend by SKU | Spend by SKU shows where it went: almost all of it H200 serving. |
| 12:48 | Invoice check | The shadow invoice is rebuilt from the usage ledger and checked against the invoice: 7,086.02 dollars against 7,089.76, a difference the check marks as a mismatch. |
| 13:01 | Daily reconciliation | The daily reconciliation report shows its runs and their checks; the latest is reconciled within half a percent. |
| 13:08 | Budget and roles | Settings hold the project's monthly budget of 2,000 dollars, and the role bindings that decide who sees what. |
| 13:15 | Observability and security | Observability, and security and audit, appear here as services in the plan. There is no audit log or tracing screen in this build. |
| 13:24 | Operator fleet | Platform staff see the whole fleet with an operator key. Allocation is 7.6 percent and utilisation 24.1 percent, with 25.4 of 336 GPUs held. |
| 13:36 | By pool and tenant | The fleet breaks down by pool and by tenant, with token economics per pool. |
| 13:41 | Weekly report | The weekly report puts the last seven days on one printable page. |
| 13:46 | Data centre | The data centre view shows sites, racks, power and alerts. Sync from the DCIM: 3 sites, 17 racks and 64 devices, unchanged. |
| 13:57 | **G. The platform assistant, end to end** (title card) | |
| 13:57 | Plan from a request | The platform assistant, end to end. From Projects, we ask it to onboard risk data into the clusters. It plans six steps, and says where we are: step 1 of 6. |
| 14:09 | Steps and what is worth knowing | Each step says why it is done or still to do. Worth knowing lists what it found: a GPU error on risk-train, and a confidential dataset to keep in a sovereign region. |
| 14:19 | Options for step 1 | For step 1, it recommends the sovereign Australian region, and explains the risk of the shared default region, where data could be placed outside the country. |
| 14:29 | Go to step | Go to step opens the right page, with the suggested choice marked and a draft ready. |
| 14:37 | Commit | We make the project sovereign. It is committed, and the assistant moves on: step 1 is done, next is step 2, hold the GPU capacity. |
| 14:46 | Capacity rule | For capacity, it recommends on-demand H200. The rule: reserve only when expected use would cost more on demand than the reservation commits you to. 792 GPU-hours last month projects to 2,409 over 3 months: 8,431.50 dollars on demand, against 49,056 for the reservation, which pays off only from 14,016 of its 17,520 hours. |
| 15:13 | Bring the data in | For bringing the data in, it recommends finishing the upload of the registered dataset, and opens the upload at the right location. |
| 15:26 | Check the upload | Check upload finds nothing there yet, so nothing is marked done. |
| 15:33 | Ask why | Ask, which option? The answer repeats the numbers and the rule, and lists its sources: the catalogue, the rate card, quotas and metering. |
| 15:44 | Reads only | The assistant reads only, and changes nothing until you commit. What you type is not stored or logged. The button keeps your place: step 2 of 6. |
| 15:54 | **H. Close: safety model and what is simulated** (title card) | |
| 15:54 | Sign-in and safety | To close: development sign-in exists only in mock mode. Real sign-in is single sign-on. |
| 16:01 | What is simulated | Everything you have seen ran against simulated back ends in the browser, with fictitious data. Usage is read through the metering adapter, and amounts through the billing adapter. Thank you for watching. |
