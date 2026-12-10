# All capabilities: script

`all-capabilities.mp4` (22 minutes 12 seconds, 1440x900, H.264 at CRF 28 with AAC 192 kbit/s, 48 kHz,
57.1 MB) walks every capability of the AI Cloud console, one action at a time, on the in-browser build with its
simulated back ends and the Harbour Bank sample (a fictitious bank). The narration says plainly that the back ends are
simulated.

It starts before anyone signs in, with how an organisation plans (the public Plan your organisation page). It then signs
in, starts from what the projects in the pipeline will need (F, predictability: the pipeline, the forecast against
supply and its recommendations), and shows each layer that delivers it: compute and bare metal (A), training (B),
inference with vLLM and llm-d (C), tokens and the gateway (D), insights (E), then the platform assistant (G) and the
close (H).

## Chapters

| Starts at | Chapter | Sub-chapters (start) |
|---|---|---|
| 0:00 | Planning: How an organisation plans before it signs in | The sign-in page (0:00), Plan your organisation (0:12), 1. Objective and pipeline (0:23), 2. Data and residency (0:34), 3. Identity and access (0:45), 4. Projects, quotas and billing (0:57), 5. Capacity (1:08), 6. Security and guardrails (1:17), 7. Measures of success (1:28), 8. Sign in and start (1:40), Ready to start (1:49), Back to sign-in (2:03) |
| 2:07 | Opening: Sign-in, roles and projects | Sign-in and roles (2:08), Application user (2:19), Developer (2:30), Admin and the organisation quota (2:40), Project GPU quotas (2:47), Ask the assistant (2:54), New project (3:01), Project home (3:15), Journeys (3:21), Guide (3:32) |
| 3:44 | F. Predictability: pipeline, forecast and supply | The pipeline (3:44), Weighted by likelihood (4:19), Add demand (4:27), Forecast and shortfall (4:40), Demand against supply (5:06), The table (5:19), Scenarios (5:34), What makes up the demand (5:44), Raise the quota (5:57), Reserve, by the rule (6:08), Alternatives (6:33), Use this (6:48), Regions and sovereignty (7:03), Ask the assistant (7:14) |
| 7:30 | A. Compute and bare metal | Bare metal (7:31), Order servers (7:43), Signed acceptance (7:51), GPU instance (8:00), Managed Kubernetes (8:10), Managed Slurm (8:24), Batch job (8:35), Training templates (8:42), Queues (8:48), Workspaces (8:59), Confidential AI (9:07) |
| 9:17 | B. Training (LLMOps) | Datasets (9:18), Add a dataset (9:28), Upload (9:34), Validated (9:42), Retrieval collections (9:47), Ingest (9:55), Search (9:59), Fine-tunes (10:11), Objectives (10:19), Base model and method (10:30), Estimate (10:39), Launch (10:56), Measures (11:02), Where the time went (11:21), Training curves (11:36), Checkpoints (11:42), Evaluation (11:50), TrainJob manifest (12:04), Compare runs (12:09), Promote (12:18), Model registry (12:23), Bring your own model (12:29), Import refused (12:35) |
| 12:48 | C. Inference with vLLM and llm-d | Model library (12:48), Model card (13:01), Choose a tier (13:13), Plan with speculative decoding (13:26), Plan notes (13:42), Review: chart and engine (13:53), Rendered manifests (14:07), Create (14:14), Shared fleet with llm-d (14:18), Deployment detail (14:38), Scale to zero (14:49), ScaledObject (14:59), LoRA adapters (15:02), Canary and promote (15:10) |
| 15:18 | D. Tokenisation: serverless tokens and the gateway | Serverless models (15:18), Reserved throughput (15:26), Playground key (15:37), Chat (15:41), View code (15:52), Compare two models (15:56), API keys (16:02), Key policy (16:11), What the gateway refuses (16:21), Routing with fallback (16:28), Guardrails (16:42), Test: masking (16:50), Test: blocked (16:55), Usage per model and key (17:01), Tokens from metering (17:08) |
| 17:18 | E. Insights | Gateway traffic (17:19), Latency and goodput (17:32), Service-level objectives (17:49), GPU utilisation (18:03), Recommendations (18:16), One resource (18:22), Usage and billing (18:27), Spend by SKU (18:36), Invoice check (18:41), Daily reconciliation (18:59), Budget and roles (19:06), Observability and security (19:13), Operator fleet (19:22), By pool and tenant (19:34), Weekly report (19:39), Data centre (19:44) |
| 19:55 | G. The platform assistant, end to end | Plan from a request (19:55), Steps and what is worth knowing (20:06), Options for step 1 (20:19), Go to step (20:30), Commit (20:37), Capacity rule (20:46), Bring the data in (21:14), Check the upload (21:27), Ask why (21:34), Reads only (21:44) |
| 21:54 | H. Close: safety model and what is simulated | Sign-in and safety (21:54), What is simulated (22:01) |

Each chapter opens on a full-screen title card for about 3 seconds, and carries a caption at the bottom right with its
label and title throughout.

## Set-up

- Build: `web/artifact/dist`, built from `907dba3` (the restyled console with the console fixes and the public
  plan page) with `npm run build:artifact`. It is served with `python3 -m http.server 8790` from that directory (or set
  `CONSOLE_URL`). The API runs in the browser at `https://api.cloud.example`; the harness reads facts through it with
  `Bearer dev:admin@harbourbank.test`. Every chapter was recorded on this one build.
- Harness: `docs/video/all-capabilities/`.
  - `rec.cjs <chapter>` records one chapter in a fresh browser (Playwright, 1440x900, a drawn cursor that shrinks on
    every press).
  - Each chapter is a fresh page load, so the sample data is as the build seeds it at the start of every chapter.
  - `ch/<chapter>.cjs` holds the actions per scene; `scenes.py` holds the narration and writes `scenes.json`.
  - `rec.cjs <chapter> --test` logs the facts and screenshots each scene; with `FAST=1` it does not wait for the
    narration.
- Determinism:
  - The page clock is fixed at 9 Dec 2026, 11:30 am (Playwright fixed time; timers keep running).
  - `Math.random`, `crypto.getRandomValues` and `crypto.randomUUID` are seeded, so the sample numbers are the same on
    every run.
  - Chapters A and F move the fixed clock 30 minutes on before they start, so the seeded cluster lab-k8s (8 x H200 in
    platform-lab) has finished provisioning and counts in the forecast.
- Facts: every number and label the narration reads was read from the screen in a test run on this build, and again
  during the recording, and matched.
  - Chapter F stops on a mismatch for the shortfall banner, the forecast table's February row and the reservation's
    amounts.
  - Text behind Why, Risk, Formula and info buttons is opened on camera before it is read.
  - The playground chat's time to first token and total time are measured live in the browser and vary between runs,
    so the narration does not read them.
- The planning chapter's page makes no API call and saves nothing (`web/app/plan/page.tsx`); its checklist is ticked
  on camera and is gone on reload.
- Everything else is done on camera:
  - In the opening, signing in as each role and creating fraud-lab.
  - In F, adding a demand item, switching scenarios and the table, and Use this on the reservation. The reservation is
    left as a draft and not reserved. Then a question to the assistant.
  - In A, ordering train-pool and verifying its acceptance signature, launching analysis-gpu, creating train-k8s and
    hpc, submitting risk-sim, running ddp-pretrain and starting analyst-notebook.
  - In B, uploading card-disputes (64 fictitious chats, `files/card-disputes.jsonl`), ingesting and searching a note,
    launching support-sft-v2, registering a checkpoint, promoting support-tone-dpo, and a refused import
    (`files/pytorch_model.bin`, 4 kB of random bytes, and `files/config.json`).
  - In C, creating chat-small, scaling it, loading an adapter and promoting a canary.
  - In D, reserving throughput, chatting, creating the mobile-app key and its policy, a route, guardrails and two tests.
  - In E, setting a priority-tier objective, the operator key and the DCIM sync.
  - In G, the sovereign commit, the upload check (cancelled) and a question.

## Audio

- Voice: Piper (en_US lessac voice, high-quality model) through its Python API with `normalize_audio=False`, one gain per
  clip to a -6 dBFS peak (`tts.py`; set `PIPER_VOICE` to the model file). Every clip was generated again for this cut.
- Per chapter (`mux_ch.py`): each clip is resampled with soxr to 48 kHz, high-passed at 70 Hz and placed at its scene's
  start. No clip is sped up, because every scene waits for its clip to finish.
- Whole film (`assemble.py`): the chapter videos are joined by stream copy and the voice tracks concatenated. A peak
  limiter (`alimiter`, ceiling 0.32) comes next, so the following two-pass loudnorm to -16 LUFS / -1.5 dBTP can stay
  linear. Then AAC 192 kbit/s at 48 kHz.

## Checks

| Check | Result |
|---|---|
| Integrated loudness (ebur128) | -16.0 LUFS |
| True peak (ebur128) | -4.5 dBTP (below -1) |
| Loudness range | 3.5 LU |
| Loudest source clip | -6.02 dBFS (none above -6) |
| loudnorm second pass | linear, -15.96 LUFS, -1.97 dBTP |
| Narration against video | no clip sped up (tempo 1.00 everywhere); every scene's clip ends before the scene does |
| Video | 1440x900, H.264 CRF 28, 25 fps; 1332.92 s, audio 1332.92 s |
| Frames | checked at least every 20 s over the whole film |
| Sync | all 148 presses fall inside their own scene; frames at the key presses (the plan link, Use this, Verify signature, Make project sovereign) show each result on screen as it is narrated |
| Errors | none: no scene threw, no locator was missing, no fact mismatched |

## Not shown, and why

- **Committing the reservation**: Use this fills in the form, and the narration says nothing is reserved until
  someone presses Reserve.
- **Audit log and tracing screens**: there are none in this build. Observability, and Security and audit, appear as
  project services, and the narration says so.
- **P/D disaggregation and expert parallel**: they exist only in chart values files, untested on hardware, and the
  console does not offer them, so they are not claimed. Speculative decoding (EAGLE-3) and the llm-d shared tier are
  shown because the wizard offers them and the review renders them.
- **Deploying an open model straight from the library**: the dedicated deployment uses a registered version of our
  own, as the console asks for a registered version first.
- **Confidential AI**: shown as "not available yet" (it waits on a partner), as the console says.
- **The playground's measured latency**: shown on screen but not read out, because it varies per run.

## Re-recording a chapter

Run these in `docs/video/all-capabilities/`, with the build served on port 8790:

1. Edit `ch/<chapter>.cjs` and the chapter's narration in `scenes.py`, then run `python3 scenes.py`.
2. Run `PIPER_VOICE=<model> <piper venv>/bin/python tts.py <chapter>`.
3. Run `FAST=1 node rec.cjs <chapter> --test`. Check the log for `ERR`, `MISMATCH` and `missing`, and check the
   screenshots in `test/<chapter>/`. Then run `node rec.cjs <chapter>`.
4. Run `python3 mux_ch.py <chapter>`.
5. Run `python3 assemble.py ../all-capabilities.mp4 plan open f a2 b c d e g h`.
6. Update the timestamps here from the `.chapters.json` it writes, and run the checks again.

The recorded chapters (`chapters/`), voice clips (`audio/`) and test output are build output and are not in the
repository.

## Script

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | **Planning: How an organisation plans before it signs in** (title card) | |
| 0:00 | The sign-in page | This is the AI Cloud console, with every back end simulated in the browser and sample data for a fictitious bank. Before anyone signs in, the sign-in page links to Plan your organisation. |
| 0:12 | Plan your organisation | Eight decisions to make before the first sign-in: what to decide, who owns it, what to have ready, and where it is done. The page makes no API call and holds no tenant data. |
| 0:23 | 1. Objective and pipeline | Step 1, objective and pipeline: the first use cases, training or inference, GPU type and count, and start month. The head of AI owns it, with a list of planned projects. |
| 0:34 | 2. Data and residency | Step 2, data and residency: the region, sovereign or standard, and the data classes. The data protection officer owns it, with the classification policy. |
| 0:45 | 3. Identity and access | Step 3, identity and access: your identity provider over SAML or OIDC, MFA, SCIM, and groups for each role. The identity team brings the IdP metadata and group names. |
| 0:57 | 4. Projects, quotas and billing | Step 4: projects, a GPU quota and a budget each, and usage or committed billing. Finance and the platform lead own it, with cost centres and a monthly budget. |
| 1:08 | 5. Capacity | Step 5, capacity: reserved or on demand, the term, and when to raise quotas. The platform lead owns it, from the pipeline in step 1. |
| 1:17 | 6. Security and guardrails | Step 6, security and guardrails: key policies and rate limits, approved models, guardrails, and an audit review owner. The security officer owns it. |
| 1:28 | 7. Measures of success | Step 7, measures of success: latency objectives, goodput, MFU for training, and GPU utilisation and idle cost, with target values per use case. |
| 1:40 | 8. Sign in and start | Step 8: the first organisation admin signs in, creates the projects, enters the pipeline and checks the forecast. |
| 1:49 | Ready to start | The ready-to-start checklist has eight items. Ticked, it reads 8 of 8. Nothing on this page is saved. |
| 2:03 | Back to sign-in | Sign in returns to the sign-in page, where the console begins. |
| 2:07 | **Opening: Sign-in, roles and projects** (title card) | |
| 2:08 | Sign-in and roles | With those decisions made, we sign in. From here we start from what the projects in the pipeline will need, then show each layer that delivers it. Development sign-in offers one user per role. |
| 2:19 | Application user | An application user sees only what that role needs: the model registry, deployments, the gateway, the playground and the operate pages. No data, fine-tuning or compute. |
| 2:30 | Developer | Sign out, and sign in as a developer. Build and compute appear: data, fine-tune, evaluate, bare metal, clusters and workloads. |
| 2:40 | Admin and the organisation quota | The admin sees every project. The heading reads 12 of 72 GPUs unallocated across the organisation. |
| 2:47 | Project GPU quotas | Each project has its own GPU quota, and together they can never hold more than the organisation's 72. |
| 2:54 | Ask the assistant | Ask the assistant takes a plain request and plans the steps in the project you pick. We come back to it near the end. |
| 3:01 | New project | A new project, fraud-lab, with a quota of 4 GPUs. Services are switched on per project. With bare metal, confidential AI, managed Slurm and workspaces turned off, 9 of the 13 in the plan remain. |
| 3:15 | Project home | Create, and the project opens on its home page, which asks what you want to do. |
| 3:21 | Journeys | Journeys are worked out from what already exists in the project. Fine-tune on my data shows 0 of 5 steps done. Upload your data comes first, and the later steps wait for it. |
| 3:32 | Guide | The Guide panel keeps a next best step and the journey in progress beside every page. From here on, we start with what the projects in the pipeline will need, then each layer that delivers it. |
| 3:44 | **F. Predictability: pipeline, forecast and supply** (title card) | |
| 3:44 | The pipeline | Chapter F: predictability. Start from what the projects in the pipeline will need. Capacity, Pipeline lists GPU work that is planned but not running yet, across all projects. The evaluation cluster: 8 H100s for platform-lab, committed, at 100 percent. The support-chat expansion: 8 H200s for support-assistant, approved, at 80. Quarterly model retraining: 16 H200s for risk-models, proposed, at 50. And a fraud detection model: 8 H100s, still an idea, at 20. |
| 4:19 | Weighted by likelihood | The forecast weights each item by its likelihood. Organisation admins approve ideas and proposals, and commit approved items. |
| 4:27 | Add demand | Project members can add demand. A document scanning batch: 2 H100s from February 2027, for 2 months. Saved, it joins the pipeline as proposed, at 50 percent. |
| 4:40 | Forecast and shortfall | The forecast takes a scenario, likely; a horizon, 6 months; and a GPU type, H200. The banner: H200 runs short from January 2027 in Sydney. P50 demand is 32.4 GPUs, P90 34, against a supply of 32 set by the GPU quota. 9 more GPUs are needed at the peak in February, and it is short in 5 of the 6 months. |
| 5:06 | Demand against supply | The chart draws the P50 demand, the band up to P90, the demand from committed items alone, and the supply: reserved capacity plus on-demand headroom within the quota. Short months are shaded, with their labels in red. |
| 5:19 | The table | Show table gives the same numbers. In February, today's run rate of 26 plus 14.4 from the pipeline makes a P50 of 40.4, and a P90 of 50, against a supply of 32: 8.4 short. |
| 5:34 | Scenarios | With committed items only, H200 is not short. All ideas adds the fraud model, but that is on H100, so for H200 it reads the same as likely. |
| 5:44 | What makes up the demand | What makes up the demand in January: today's metered run rate, 16 in risk-models and 8 in platform-lab; the support-chat expansion, weighted to 6.4; and support-assistant's own run rate of 2. |
| 5:57 | Raise the quota | Then the recommendations. Raise the H200 quota from 32 to 41, which covers the P50 peak of 40.4. A quota is a limit, not a charge. |
| 6:08 | Reserve, by the rule | Reserve 8 H200s from January 2027 for 5 months. Why opens the rule, the same one the assistant uses. The forecast puts 29,200 GPU-hours on them: 102,200 dollars on demand, against 81,760 committed for the reservation, which pays off from 23,360 of those hours. So reserving costs less. |
| 6:33 | Alternatives | The alternatives: rightsize the idle risk-batch cluster, which frees 6 GPUs; or reserve H100 for the evaluation cluster, where Why shows the rule cannot be applied, because the rate card has no reserved H100 price. |
| 6:48 | Use this | Use this opens Quotas and reservations with the form filled in: Sydney, H200, 8 GPUs, 5 months, from 1 January 2027, each marked as suggested. Nothing is reserved until someone presses Reserve, and we don't. |
| 7:03 | Regions and sovereignty | Regions and sovereignty: Sydney and Melbourne are sovereign eligible; Seoul is partner capacity, in preview. A project is made sovereign here, as the assistant does in chapter G. |
| 7:14 | Ask the assistant | The assistant takes the same question: will we have enough H200s for the projects in the pipeline? The pipeline is reviewed and the forecast run, so it is on step 4 of 6, choosing an action, with the forecast's recommendations as its options. |
| 7:30 | **A. Compute and bare metal** (title card) | |
| 7:31 | Bare metal | Chapter A: compute and bare metal, the first layer that delivers capacity. Bare metal is whole GPU servers on your own network overlay, with hardened images, billed per node-hour from acceptance. |
| 7:43 | Order servers | We order one H100 node of eight GPUs, called train-pool, with a hardened image. The allocation opens straight away. |
| 7:51 | Signed acceptance | Billing starts only after acceptance. The acceptance report is signed, and Verify signature confirms it: signature valid. |
| 8:00 | GPU instance | For smaller work, GPU instances offer whole or fractional GPUs. analysis-gpu takes half an H100, at 2.75 dollars per GPU-hour. |
| 8:10 | Managed Kubernetes | Managed Kubernetes clusters come from the catalogue's shapes. train-k8s uses the small H200 shape, one node of eight GPUs, in the Sydney region, on Kubernetes 1.32. It shows as provisioning, ready in about a minute. |
| 8:24 | Managed Slurm | Slurm runs on your Kubernetes capacity, with a login node and a shared filesystem. The cluster hpc on lab-k8s is ready, with one node of eight H200 GPUs. |
| 8:35 | Batch job | A batch script goes in as risk-sim, and waits in the queue as pending. |
| 8:42 | Training templates | Training templates start a ready-made job. ddp-pretrain is running, on two H200 GPUs. |
| 8:48 | Queues | Kueue admits jobs when the project's GPU quota has room, higher priority first. The queue shows 2 GPUs admitted of 24, and the Kueue manifests behind it. |
| 8:59 | Workspaces | Workspaces are JupyterLab servers. analyst-notebook runs on a one-GPU profile, which counts against the quota while it runs. |
| 9:07 | Confidential AI | Confidential AI, GPU enclaves with attestation, is in the plan but shows as not available yet. The console says so rather than pretending. |
| 9:17 | **B. Training (LLMOps)** (title card) | |
| 9:18 | Datasets | Chapter B: training. In the support-assistant project, Data holds the training datasets. Validation keeps counts and line numbers, never content. |
| 9:28 | Add a dataset | A dataset can be registered from the project's object storage prefix, or uploaded as a file. |
| 9:34 | Upload | We upload card-disputes, 64 chats, classified confidential. |
| 9:42 | Validated | Validation reports it ready: 64 training examples. |
| 9:47 | Retrieval collections | Retrieval collections chunk, embed and store documents per project, for retrieval-augmented generation. Here is card-policies. |
| 9:55 | Ingest | We ingest a short policy note. |
| 9:59 | Search | Then search: how long does an international transfer take? The note comes back with a score of 0.040: transfers cost 10 dollars and most arrive in 1 to 3 business days. |
| 10:11 | Fine-tunes | Fine-tune lists the project's runs: a reinforcement run still training, a QLoRA run ready to promote, and a preference-tuning run. |
| 10:19 | Objectives | A new fine-tune starts from the objective: supervised fine-tuning, preference tuning, reinforcement fine-tuning, distillation, continued pre-training or vision-language. |
| 10:30 | Base model and method | Then the base model and the method: LoRA, QLoRA or full parameter, and the training dataset. |
| 10:39 | Estimate | Before launch, the estimate: 58 cents, for 0.17 GPU-hours of H200 training at 3.50 dollars each, about 12 steps over 57 training rows. The info button beside Rate card prices says they come from the billing rate card. |
| 10:56 | Launch | Launch, and support-sft-v2 is queued as a training job. |
| 11:02 | Measures | A finished 70-billion-parameter QLoRA run shows its measures: 890.6 tokens per second per GPU, model FLOPs utilisation of 25.4 percent, 251.5 of 989 teraflops, and a goodput of 10 percent, 67 seconds productive out of 11 minutes. |
| 11:21 | Where the time went | Where the time went explains the low goodput: start-up and checkpoints took most of the wall time. The MFU formula opens under the Formula button, and the insights say what to change: save checkpoints less often, and cache the image and weights. |
| 11:36 | Training curves | The preference-tuning run shows its training curves: reward margin and preference accuracy. |
| 11:42 | Checkpoints | Its checkpoints carry the held-out loss. Step 200 has the lowest, 0.3817, and we register it. |
| 11:50 | Evaluation | Evaluation gates promotion. The benchmark gate passed, and the judge win rate is 63 percent over 200 prompts: 118 wins, 16 ties and 66 for the base model, against a minimum of 55. |
| 12:04 | TrainJob manifest | Every run has its manifest: a TrainJob, labelled for the Kueue queue. |
| 12:09 | Compare runs | Compare runs puts them side by side. By model FLOPs utilisation, the preference-tuning run leads at 35.2 percent. |
| 12:18 | Promote | Fine-tune and promote: support-tone-dpo has passed its gates, so we promote it. |
| 12:23 | Model registry | The registry keeps its versions: version 1 live, and the new version 2 as a candidate. |
| 12:29 | Bring your own model | You can also bring your own weights. Each import runs its checks; this one passed all six. |
| 12:35 | Import refused | We try to import a pickle file with a config. The console hashes both files, then refuses the import: the file type and safetensors header checks fail. Only safetensors weights are accepted. |
| 12:48 | **C. Inference with vLLM and llm-d** (title card) | |
| 12:48 | Model library | Chapter C: inference with vLLM and llm-d. The model library holds 32 models: 7 serverless, 20 NIM microservices, 10 open models and 5 of your own. |
| 13:01 | Model card | A model card gives the prices, context length, licence, and the ways to serve it: serverless, dedicated, the llm-d shared fleet, or self-managed on bare metal. |
| 13:13 | Choose a tier | New deployment. We pick one of our own registered versions, then the tier: serverless, dedicated, shared fleet or bare metal. |
| 13:26 | Plan with speculative decoding | Dedicated, with speculative decoding through an EAGLE-3 draft head. The plan recommends one H200, tensor parallel 1, one replica, for 2,555 dollars a month at 3.50 dollars per GPU-hour, on the vLLM engine. |
| 13:42 | Plan notes | The notes explain the choice: a single tenant, and speculative decoding lowers time per output token when drafts are accepted, on the same GPUs and price. |
| 13:53 | Review: chart and engine | Review names what will be applied: the vllm-endpoint chart, version 0.3.0, with vLLM v0.35.0, applied by an Argo CD Application. The values tab shows the settings. |
| 14:07 | Rendered manifests | The rendered Deployment carries the speculative decoding configuration on the vLLM command line. |
| 14:14 | Create | We name it chat-small and create it. |
| 14:18 | Shared fleet with llm-d | On the shared fleet tier, llm-d routes requests by prefix cache and load. The review renders the InferencePool, the InferenceObjective and the Helm release that apply it. |
| 14:38 | Deployment detail | chat-small is ready. With no traffic yet, time to first token shows a dash; time per output token reads 16 milliseconds at the median, 27 at p95. |
| 14:49 | Scale to zero | Autoscaling: scale to zero, with a maximum of two replicas. Saved, it reads replicas 0 to 2, and holds no GPUs when idle. |
| 14:59 | ScaledObject | Scaling is rendered as a KEDA ScaledObject. |
| 15:02 | LoRA adapters | Many fine-tuned adapters can share one base deployment. We load support-tone onto support-chat, and it shows as loaded. |
| 15:10 | Canary and promote | Endpoints carry the traffic split. support-chat runs a 10 percent canary; Promote moves it to 100 percent stable. |
| 15:18 | **D. Tokenisation: serverless tokens and the gateway** (title card) | |
| 15:18 | Serverless models | Chapter D: tokenisation, serverless tokens and the gateway. Serverless models are shared-pool models, billed per token. |
| 15:26 | Reserved throughput | Reserved throughput holds tokens per minute: here, 5,000 tokens a minute, priced per thousand tokens per minute per hour. The API tabs show how to call it. |
| 15:37 | Playground key | The playground makes a key for this tab only. |
| 15:41 | Chat | We ask what fees apply to an international transfer. The reply streams, with its time to first token and total time measured on the page. Prompts and replies are not stored. |
| 15:52 | View code | View code gives the same call to copy. |
| 15:56 | Compare two models | Compare sends one prompt to two models at once, with the same parameters, and marks the faster. |
| 16:02 | API keys | API keys. We create one for a mobile app. The secret is shown once; the console keeps only the last four characters. |
| 16:11 | Key policy | Its policy is tighter than the project's: 120 requests and 50,000 tokens a minute, a budget of 2 million tokens a month, and two approved models. |
| 16:21 | What the gateway refuses | The gateway refuses what the policy does not allow, for example when the token budget is used up, or a model is not approved. |
| 16:28 | Routing with fallback | A route picks a model by rule. Route support sends summarising tasks to a cheaper model under 0.3 dollars per million output tokens, with a fallback; anything else goes to support-chat, falling back to a larger model. |
| 16:42 | Guardrails | Guardrails: jailbreak detection, and masking personal data on the way in and out. Saved, 3 of 6 rails are on. |
| 16:50 | Test: masking | A test prompt with a card number and an email is allowed, with both masked. |
| 16:55 | Test: blocked | A prompt that tries to override the model's instructions is blocked by jailbreak detection. |
| 17:01 | Usage per model and key | The gateway's usage shows the top models and the top keys, so you see which applications send the tokens. |
| 17:08 | Tokens from metering | On Usage and billing, tokens by model come from the metering adapter and the amounts from the billing adapter. The console does not count tokens or set prices itself. |
| 17:18 | **E. Insights** (title card) | |
| 17:19 | Gateway traffic | Chapter E: insights. Gateway traffic: 116 requests, a cache hit rate of 94.6 percent of prompt tokens, and a 46 millisecond time to first token at the median. |
| 17:32 | Latency and goodput | Latency and goodput. 91 of 116 requests met their objectives, a goodput of 78.5 percent. Time to first token is 73 milliseconds at p95; inter-token latency is 19 at p95, against an objective of 11. |
| 17:49 | Service-level objectives | Objectives can be set per key or per tier. We set the priority tier to 500 milliseconds to first token and 30 between tokens. Goodput rises to 79.3 percent, 92 of 116. |
| 18:03 | GPU utilisation | GPU utilisation in risk-models: 16.5 GPUs held, 51.8 percent busy, 6,498 dollars of cost, of which 3,199 is idle. |
| 18:16 | Recommendations | Each resource gets a recommendation: a health check, rightsizing, or release. |
| 18:22 | One resource | analyst-notebook was busy only 0.7 of 24 GPU-hours. |
| 18:27 | Usage and billing | Usage and billing for support-assistant: 588.02 dollars over 7 days, with every chart also available as a table. |
| 18:36 | Spend by SKU | Spend by SKU shows where it went: almost all of it H200 serving. |
| 18:41 | Invoice check | The shadow invoice is rebuilt from the usage ledger and checked against the invoice: 7,086.02 dollars against 7,089.76, a difference of 3.74, or 0.05 percent, within the 0.5 percent tolerance. |
| 18:59 | Daily reconciliation | The daily reconciliation report shows its runs and their checks; the latest is reconciled within half a percent. |
| 19:06 | Budget and roles | Settings hold the project's monthly budget of 2,000 dollars, and the role bindings that decide who sees what. |
| 19:13 | Observability and security | Observability, and security and audit, appear here as services in the plan. There is no audit log or tracing screen in this build. |
| 19:22 | Operator fleet | Platform staff see the whole fleet with an operator key. Allocation is 7.6 percent and utilisation 24.1 percent, with 25.4 of 336 GPUs held. |
| 19:34 | By pool and tenant | The fleet breaks down by pool and by tenant, with token economics per pool. |
| 19:39 | Weekly report | The weekly report puts the last seven days on one printable page. |
| 19:44 | Data centre | The data centre view shows sites, racks, power and alerts. Sync from the DCIM: 3 sites, 17 racks and 64 devices, unchanged. |
| 19:55 | **G. The platform assistant, end to end** (title card) | |
| 19:55 | Plan from a request | The platform assistant, end to end. From Projects, we ask it to onboard risk data into the clusters. It plans six steps, and says where we are: step 1 of 6. |
| 20:06 | Steps and what is worth knowing | The list shows each step's status; a step shows its reason when it is opened. Worth knowing lists what the assistant found: a GPU error on risk-train, and a confidential dataset to keep in a sovereign region. |
| 20:19 | Options for step 1 | For step 1, it recommends the sovereign Australian region. Risk is opened on the shared default region to show why not: data could be placed outside the country. |
| 20:30 | Go to step | Go to step opens the right page, with the suggested choice marked and a draft ready. |
| 20:37 | Commit | We make the project sovereign. It is committed, and the assistant moves on: step 1 is done, next is step 2, hold the GPU capacity. |
| 20:46 | Capacity rule | For capacity, it recommends on-demand H200, and Why opens the rule: reserve only when expected use would cost more on demand than the reservation commits you to. 792 GPU-hours last month projects to 2,409 over 3 months: 8,431.50 dollars on demand, against 49,056 for the reservation, which pays off only from 14,016 of its 17,520 hours. |
| 21:14 | Bring the data in | For bringing the data in, it recommends finishing the upload of the registered dataset, and opens the upload at the right location. |
| 21:27 | Check the upload | Check upload finds nothing there yet, so nothing is marked done. |
| 21:34 | Ask why | Ask, which option? The answer repeats the numbers and the rule, and lists its sources: the catalogue, the rate card, quotas and metering. |
| 21:44 | Reads only | The assistant reads only, and changes nothing until you commit. What you type is not stored or logged. The button keeps your place: step 2 of 6. |
| 21:54 | **H. Close: safety model and what is simulated** (title card) | |
| 21:54 | Sign-in and safety | To close: development sign-in exists only in mock mode. Real sign-in is single sign-on. |
| 22:01 | What is simulated | Everything you have seen ran against simulated back ends in the browser, with fictitious data. Usage is read through the metering adapter, and amounts through the billing adapter. Thank you for watching. |
