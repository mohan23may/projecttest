# All capabilities: script

`all-capabilities.mp4` (23 minutes 12 seconds, 1440x900, H.264 at CRF 28 with AAC 192 kbit/s, 48 kHz,
59.1 MB) walks every capability of the AI Cloud console, one action at a time, on the in-browser build with its
simulated back ends and the Harbour Bank sample (a fictitious bank). The narration says plainly that the back ends are
simulated.

It follows the order an organisation works in. It starts before anyone signs in, with how an organisation plans (the
public Plan your organisation page). Chapter 1 signs in as the organisation admin and signs off the contract, so the
allocated GPU capacity comes first: committed, reserved, allocated to projects, unallocated and in use. Then projects
and roles (2), compute and bare metal (3), the forecast against the pipeline (4), training (5), inference with vLLM and
llm-d (6), tokens and the gateway (7), insights (8), the platform assistant (9) and the close (10).

## Chapters

| Starts at | Chapter | Sub-chapters (start) |
|---|---|---|
| 0:00 | Planning: How an organisation plans before it signs in | The sign-in page (0:00), Plan your organisation (0:12), Steps 1 to 4 (0:22), Steps 5 to 8 (0:36), Ready to start (0:50), Back to sign-in (1:03) |
| 1:07 | 1. Contract sign-off and allocated capacity | Sign in as the organisation admin (1:07), Contract and capacity (1:17), Committed, reserved, allocated (1:30), By type, region and project (1:50), Terms of the order (2:09), Accept and sign (2:22), Verify the signature (2:35) |
| 2:40 | 2. Projects, roles and quotas | Unallocated GPUs (2:40), Sign-in and roles (2:51), Application user (2:59), Developer (3:11), Admin and the organisation quota (3:20), Project GPU quotas (3:26), Ask the assistant (3:33), New project (3:40), Project home (3:58), Journeys (4:04), Guide (4:15) |
| 4:24 | 3. Compute and bare metal | Bare metal (4:25), Order servers (4:38), Signed acceptance (4:46), GPU instance (4:54), Managed Kubernetes (5:04), Managed Slurm (5:19), Batch job (5:30), Training templates (5:37), Queues (5:43), Workspaces (5:54), Confidential AI (6:02) |
| 6:12 | 4. Forecast: pipeline, demand and supply | The pipeline (6:12), Weighted by likelihood (6:49), Add demand (6:57), Forecast and shortfall (7:09), Demand against supply (7:37), The table (7:51), Scenarios (8:05), What makes up the demand (8:16), Raise the quota (8:29), Reserve, by the rule (8:40), Alternatives (9:04), Use this (9:20), Regions and sovereignty (9:35), Ask the assistant (9:46) |
| 10:02 | 5. Training (LLMOps) | Datasets (10:02), Add a dataset (10:12), Upload (10:18), Validated (10:27), Retrieval collections (10:31), Ingest (10:40), Search (10:44), Fine-tunes (10:55), Objectives (11:04), Base model and method (11:14), Estimate (11:24), Launch (11:41), Measures (11:46), Where the time went (12:05), Training curves (12:22), Checkpoints (12:28), Evaluation (12:36), TrainJob manifest (12:50), Compare runs (12:55), Promote (13:04), Model registry (13:09), Bring your own model (13:15), Import refused (13:21) |
| 13:34 | 6. Inference with vLLM and llm-d | Model library (13:34), Model card (13:47), Choose a tier (13:59), Plan with speculative decoding (14:12), Plan notes (14:28), Review: chart and engine (14:39), Rendered manifests (14:53), Create (15:00), Shared fleet with llm-d (15:04), Deployment detail (15:24), Scale to zero (15:35), ScaledObject (15:45), LoRA adapters (15:48), Canary and promote (15:56) |
| 16:04 | 7. Tokenisation: serverless tokens and the gateway | Serverless models (16:04), Reserved throughput (16:13), Playground key (16:23), Chat (16:27), View code (16:38), Compare two models (16:42), API keys (16:48), Key policy (16:57), What the gateway refuses (17:07), Routing with fallback (17:15), Guardrails (17:29), Test: masking (17:37), Test: blocked (17:42), Usage per model and key (17:47), Tokens from metering (17:54) |
| 18:05 | 8. Insights | Gateway traffic (18:05), Latency and goodput (18:18), Service-level objectives (18:36), GPU utilisation (18:50), Recommendations (19:03), One resource (19:09), Usage and billing (19:14), Spend by SKU (19:23), Invoice check (19:28), Daily reconciliation (19:46), Budget and roles (19:53), Observability and security (20:00), Operator fleet (20:09), By pool and tenant (20:21), Weekly report (20:26), Data centre (20:31) |
| 20:41 | 9. The platform assistant, end to end | Plan from a request (20:42), Steps and what is worth knowing (20:54), Options for step 1 (21:07), Go to step (21:18), Commit (21:25), Capacity rule (21:35), Bring the data in (22:03), Check the upload (22:15), Ask why (22:22), Reads only (22:33) |
| 22:43 | 10. Close: safety model and what is simulated | Sign-in and safety (22:43), What is simulated (23:01) |

Each chapter opens on a full-screen title card for about 3 seconds, and carries a caption at the bottom right with its
label and title throughout.

## Set-up

- Build: `web/artifact/dist`, built from `4c16bb6` (the restyled console with the public plan page, the
  Contract and capacity tab and the tightened screens) with `npm run build:artifact`. It is served with `python3 -m http.server 8790` from that directory (or set
  `CONSOLE_URL`). The API runs in the browser at `https://api.cloud.example`; the harness reads facts through it with
  `Bearer dev:admin@harbourbank.test`. Every chapter was recorded on this one build.
- Harness: `docs/video/all-capabilities/`.
  - `rec.cjs <chapter>` records one chapter in a fresh browser (Playwright, 1440x900, a drawn cursor that shrinks on
    every press).
  - Each chapter is a fresh page load, so the sample data is as the build seeds it at the start of every chapter.
    The contract is seeded unsigned and is signed on camera in chapter 1; from chapter 2 on, the shared prep
    (`ch/prep.cjs`) signs it through the API before signing in, so later chapters show the state chapter 1 leaves.
  - `ch/<chapter>.cjs` holds the actions per scene; `scenes.py` holds the narration and writes `scenes.json`.
  - `rec.cjs <chapter> --test` logs the facts and screenshots each scene; with `FAST=1` it does not wait for the
    narration.
- Determinism:
  - The page clock is fixed at 9 Dec 2026, 11:30 am (Playwright fixed time; timers keep running).
  - `Math.random`, `crypto.getRandomValues` and `crypto.randomUUID` are seeded, so the sample numbers are the same on
    every run.
  - Chapters 3 and 4 move the fixed clock 30 minutes on before they start, so the seeded cluster lab-k8s (8 x H200 in
    platform-lab) has finished provisioning and counts in the forecast.
- Facts: every number and label the narration reads was read from the screen in a test run on this build, and again
  during the recording, and matched.
  - Chapter 4 stops on a mismatch for the shortfall banner, the forecast table's February row and the reservation's
    amounts.
  - Text behind Why, Risk, Formula, Details and info buttons, and the terms of the order, is opened on camera before it is read.
  - The playground chat's time to first token and total time are measured live in the browser and vary between runs,
    so the narration does not read them.
- The planning chapter's page makes no API call and saves nothing (`web/app/plan/page.tsx`); its checklist is ticked
  on camera and is gone on reload.
- Everything else is done on camera:
  - In 1, signing in as the organisation admin, opening the terms, Accept contract, Confirm and sign, and Verify
    signature.
  - In 2, signing out and in as each role and creating fraud-lab.
  - In 4, adding a demand item, switching scenarios and the table, and Use this on the reservation. The reservation is
    left as a draft and not reserved. Then a question to the assistant.
  - In 3, ordering train-pool and verifying its acceptance signature, launching analysis-gpu, creating train-k8s and
    hpc, submitting risk-sim, running ddp-pretrain and starting analyst-notebook.
  - In 5, uploading card-disputes (64 fictitious chats, `files/card-disputes.jsonl`), ingesting and searching a note,
    launching support-sft-v2, registering a checkpoint, promoting support-tone-dpo, and a refused import
    (`files/pytorch_model.bin`, 4 kB of random bytes, and `files/config.json`).
  - In 6, creating chat-small, scaling it, loading an adapter and promoting a canary.
  - In 7, reserving throughput, chatting, creating the mobile-app key and its policy, a route, guardrails and two tests.
  - In 8, setting a priority-tier objective, the operator key and the DCIM sync.
  - In 9, the sovereign commit, the upload check (cancelled) and a question.

## Audio

- Voice: Piper (en_US lessac voice, high-quality model) through its Python API with `normalize_audio=False`, one gain per
  clip to a -6 dBFS peak (`tts.py`; set `PIPER_VOICE` to the model file). Clips are cached by a hash of their text: every clip whose text changed for this cut was generated again, the rest are
  unchanged.
- Per chapter (`mux_ch.py`): each clip is resampled with soxr to 48 kHz, high-passed at 70 Hz and placed at its scene's
  start. No clip is sped up, because every scene waits for its clip to finish.
- Whole film (`assemble.py`): the chapter videos are joined by stream copy and the voice tracks concatenated. A peak
  limiter (`alimiter`, ceiling 0.32) comes next, so the following two-pass loudnorm to -16 LUFS / -1.5 dBTP can stay
  linear. Then AAC 192 kbit/s at 48 kHz.

## Checks

| Check | Result |
|---|---|
| Integrated loudness (ebur128) | -16.0 LUFS |
| True peak (ebur128) | -4.7 dBTP (below -1) |
| Loudness range | 3.6 LU |
| Loudest source clip | -6.02 dBFS (none above -6) |
| loudnorm second pass | linear, -15.96 LUFS, -1.93 dBTP |
| Narration against video | no clip sped up (tempo 1.00 everywhere); every scene's clip ends before the scene does |
| Video | 1440x900, H.264 CRF 28, 25 fps; 1392.92 s, audio 1392.92 s |
| Frames | checked at least every 20 s over the whole film |
| Sync | all 158 presses fall inside their own scene; frames at the key presses (Review and sign, Confirm and sign, both Verify signature presses, Use this, Make project sovereign) show each result on screen as it is narrated |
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
5. Run `python3 assemble.py ../all-capabilities.mp4 plan contract open a2 f b c d e g h`.
6. Update the timestamps here from the `.chapters.json` it writes, and run the checks again.

The recorded chapters (`chapters/`), voice clips (`audio/`) and test output are build output and are not in the
repository.

## Script

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | **Planning: How an organisation plans before it signs in** (title card) | |
| 0:00 | The sign-in page | This is the AI Cloud console, with every back end simulated in the browser and sample data for a fictitious bank. Before anyone signs in, the sign-in page links to Plan your organisation. |
| 0:12 | Plan your organisation | Eight decisions to make before the first sign-in, each with an owner, what to have ready, and where it is done. The page makes no API call and holds no tenant data. |
| 0:22 | Steps 1 to 4 | The objective and pipeline, owned by the head of AI. Data and residency, by the data protection officer. Identity and access, by the identity team. Projects, quotas and billing, by finance and the platform lead. |
| 0:36 | Steps 5 to 8 | Capacity, reserved or on demand, by the platform lead. Security and guardrails, by the security officer. Measures of success. And last, the first organisation admin signs in and sets up the projects. |
| 0:50 | Ready to start | The ready-to-start checklist has eight items. Ticked, it reads 8 of 8. Nothing on this page is saved. |
| 1:03 | Back to sign-in | Sign in returns to the sign-in page. |
| 1:07 | **1. Contract sign-off and allocated capacity** (title card) | |
| 1:07 | Sign in as the organisation admin | Chapter 1: the contract. The organisation admin signs in. Projects says the contract is awaiting sign-off, with a link to review and sign it. |
| 1:17 | Contract and capacity | Contract and capacity is the first tab of Capacity, for organisation admins only. The status reads unsigned, awaiting your sign-off, for order ORD-2026-0117. |
| 1:30 | Committed, reserved, allocated | Five tiles. Committed: 72 GPUs, 24 H100 and 32 H200. Reserved: 0. Allocated to projects: 60, across 4 projects. Unallocated: 12, for new projects. And in use, running now: 24.5. |
| 1:50 | By type, region and project | By GPU type and region, all of it is in au-syd-1: H100 with a quota of 24 and 8.5 in use, H200 with 32 and 16 in use. Per project, the GPU quotas are 8 for my-lab, 24 for platform-lab, 20 for risk-models and 8 for support-assistant. |
| 2:09 | Terms of the order | The terms of the order: 9 services, from GPU instances to Slurm; shared and connected; not sovereign; usage billing. The page shows no prices: amounts come only from the billing platform. |
| 2:22 | Accept and sign | Accept contract asks for confirmation, and Confirm and sign records it: signed by admin@harbourbank.test on 9 December 2026. Billing and the allocation now rest on a signed record. |
| 2:35 | Verify the signature | Verify signature checks the signed record: signature valid. |
| 2:40 | **2. Projects, roles and quotas** (title card) | |
| 2:40 | Unallocated GPUs | Chapter 2: projects. With the contract signed, the banner on Projects is gone. The heading, 12 of 72 GPUs unallocated, links back to the contract. |
| 2:51 | Sign-in and roles | Development sign-in offers one user per role. We sign out, to see what each role gets. |
| 2:59 | Application user | An application user sees only what that role needs: the model registry, deployments, the gateway, the playground and the operate pages. No data, fine-tuning or compute. |
| 3:11 | Developer | Sign out, and sign in as a developer. Build and compute appear: data, fine-tune, evaluate, bare metal, clusters and workloads. |
| 3:20 | Admin and the organisation quota | Back as the admin, every project is listed, with its environment, services and clusters. |
| 3:26 | Project GPU quotas | Each project has its own GPU quota, and together they can never hold more than the 72 in the contract. |
| 3:33 | Ask the assistant | Ask the assistant takes a plain request and plans the steps in the project you pick. We come back to it near the end. |
| 3:40 | New project | A new project, fraud-lab, with a quota of 4 GPUs. Services are switched on per project, from the 13 in the plan, more than the 9 the order listed. With bare metal, confidential AI, managed Slurm and workspaces turned off, 9 of the 13 in the plan remain. |
| 3:58 | Project home | Create, and the project opens on its home page, which asks what you want to do. |
| 4:04 | Journeys | Journeys are worked out from what already exists in the project. Fine-tune on my data shows 0 of 5 steps done. Upload your data comes first, and the later steps wait for it. |
| 4:15 | Guide | The Guide panel keeps a next best step and the journey in progress beside every page. Next, the compute that runs on this capacity. |
| 4:24 | **3. Compute and bare metal** (title card) | |
| 4:25 | Bare metal | Chapter 3: compute and bare metal, the first layer on the contracted capacity. Bare metal is whole GPU servers on your own network overlay, with hardened images, billed per node-hour from acceptance. |
| 4:38 | Order servers | We order one H100 node of eight GPUs, called train-pool, with a hardened image. The allocation opens straight away. |
| 4:46 | Signed acceptance | Billing starts only after acceptance. The acceptance report is signed, and Verify signature confirms it: signature valid. |
| 4:54 | GPU instance | For smaller work, GPU instances offer whole or fractional GPUs. analysis-gpu takes half an H100, at 2.75 dollars per GPU-hour. |
| 5:04 | Managed Kubernetes | Managed Kubernetes clusters come from the catalogue's shapes. train-k8s uses the small H200 shape, one node of eight GPUs, in the Sydney region, on Kubernetes 1.32. It shows as provisioning, ready in about a minute. |
| 5:19 | Managed Slurm | Slurm runs on your Kubernetes capacity, with a login node and a shared filesystem. The cluster hpc on lab-k8s is ready, with one node of eight H200 GPUs. |
| 5:30 | Batch job | A batch script goes in as risk-sim, and waits in the queue as pending. |
| 5:37 | Training templates | Training templates start a ready-made job. ddp-pretrain is running, on two H200 GPUs. |
| 5:43 | Queues | Kueue admits jobs when the project's GPU quota has room, higher priority first. The queue shows 2 GPUs admitted of 24, and the Kueue manifests behind it. |
| 5:54 | Workspaces | Workspaces are JupyterLab servers. analyst-notebook runs on a one-GPU profile, which counts against the quota while it runs. |
| 6:02 | Confidential AI | Confidential AI, GPU enclaves with attestation, is in the plan but shows as not available yet. The console says so rather than pretending. |
| 6:12 | **4. Forecast: pipeline, demand and supply** (title card) | |
| 6:12 | The pipeline | Chapter 4: the forecast. With the contract's capacity allocated and running, will it cover the pipeline? Capacity, Pipeline lists GPU work that is planned but not running yet, across all projects. The evaluation cluster: 8 H100s for platform-lab, committed, at 100 percent. The support-chat expansion: 8 H200s for support-assistant, approved, at 80. Quarterly model retraining: 16 H200s for risk-models, proposed, at 50. And a fraud detection model: 8 H100s, still an idea, at 20. |
| 6:49 | Weighted by likelihood | The forecast weights each item by its likelihood. Organisation admins approve ideas and proposals, and commit approved items. |
| 6:57 | Add demand | Project members can add demand. A document scanning batch: 2 H100s from February 2027, for 2 months. Saved, it joins the pipeline as proposed, at 50 percent. |
| 7:09 | Forecast and shortfall | The forecast takes a scenario, likely; a horizon, 6 months; and a GPU type, H200. The banner: H200 runs short from January 2027 in Sydney. P50 demand is 32.4 GPUs, P90 34, against a supply of 32: the contracted H200 quota, with nothing reserved. 9 more GPUs are needed at the peak in February, and it is short in 5 of the 6 months. |
| 7:37 | Demand against supply | The chart draws the P50 demand, the band up to P90, the demand from committed items alone, and the supply: reserved capacity plus on-demand headroom within the quota. Short months are shaded, with their labels in red. |
| 7:51 | The table | Show table gives the same numbers. In February, today's run rate of 26 plus 14.4 from the pipeline makes a P50 of 40.4, and a P90 of 50, against a supply of 32: 8.4 short. |
| 8:05 | Scenarios | With committed items only, H200 is not short. All ideas adds the fraud model, but that is on H100, so for H200 it reads the same as likely. |
| 8:16 | What makes up the demand | What makes up the demand in January: today's metered run rate, 16 in risk-models and 8 in platform-lab; the support-chat expansion, weighted to 6.4; and support-assistant's own run rate of 2. |
| 8:29 | Raise the quota | Then the recommendations. Raise the H200 quota from 32 to 41, which covers the P50 peak of 40.4. A quota is a limit, not a charge. |
| 8:40 | Reserve, by the rule | Reserve 8 H200s from January 2027 for 5 months. Why opens the rule, the same one the assistant uses. The forecast puts 29,200 GPU-hours on them: 102,200 dollars on demand, against 81,760 committed for the reservation, which pays off from 23,360 of those hours. So reserving costs less. |
| 9:04 | Alternatives | The alternatives: rightsize the idle risk-batch cluster, which frees 6 GPUs; or reserve H100 for the evaluation cluster, where Why shows the rule cannot be applied, because the rate card has no reserved H100 price. |
| 9:20 | Use this | Use this opens Quotas and reservations with the form filled in: Sydney, H200, 8 GPUs, 5 months, from 1 January 2027, each marked as suggested. Nothing is reserved until someone presses Reserve, and we don't. |
| 9:35 | Regions and sovereignty | Regions and sovereignty: Sydney and Melbourne are sovereign eligible; Seoul is partner capacity, in preview. A project is made sovereign here, as the assistant does in chapter 9. |
| 9:46 | Ask the assistant | The assistant takes the same question: will we have enough H200s for the projects in the pipeline? The pipeline is reviewed and the forecast run, so it is on step 4 of 6, choosing an action, with the forecast's recommendations as its options. |
| 10:02 | **5. Training (LLMOps)** (title card) | |
| 10:02 | Datasets | Chapter 5: training. In the support-assistant project, Data holds the training datasets. Validation keeps counts and line numbers, never content. |
| 10:12 | Add a dataset | A dataset can be registered from the project's object storage prefix, or uploaded as a file. |
| 10:18 | Upload | We upload card-disputes, 64 chats, classified confidential. |
| 10:27 | Validated | Validation reports it ready: 64 training examples. |
| 10:31 | Retrieval collections | Retrieval collections chunk, embed and store documents per project, for retrieval-augmented generation. Here is card-policies. |
| 10:40 | Ingest | We ingest a short policy note. |
| 10:44 | Search | Then search: how long does an international transfer take? The note comes back with a score of 0.040: transfers cost 10 dollars and most arrive in 1 to 3 business days. |
| 10:55 | Fine-tunes | Fine-tune lists the project's runs: a reinforcement run still training, a QLoRA run ready to promote, and a preference-tuning run. |
| 11:04 | Objectives | A new fine-tune starts from the objective: supervised fine-tuning, preference tuning, reinforcement fine-tuning, distillation, continued pre-training or vision-language. |
| 11:14 | Base model and method | Then the base model and the method: LoRA, QLoRA or full parameter, and the training dataset. |
| 11:24 | Estimate | Before launch, the estimate: 58 cents, for 0.17 GPU-hours of H200 training at 3.50 dollars each, about 12 steps over 57 training rows. The info button beside Rate card prices says they come from the billing rate card. |
| 11:41 | Launch | Launch, and support-sft-v2 is queued as a training job. |
| 11:46 | Measures | A finished 70-billion-parameter QLoRA run shows its measures: 890.6 tokens per second per GPU, model FLOPs utilisation of 25.4 percent, 251.5 of 989 teraflops, and a goodput of 10 percent, 67 seconds productive out of 11 minutes. |
| 12:05 | Where the time went | Where the time went explains the low goodput: start-up and checkpoints took most of the wall time. The MFU formula opens under the Formula button, and the insights say what to change: save checkpoints less often, and cache the image and weights. |
| 12:22 | Training curves | The preference-tuning run shows its training curves: reward margin and preference accuracy. |
| 12:28 | Checkpoints | Its checkpoints carry the held-out loss. Step 200 has the lowest, 0.3817, and we register it. |
| 12:36 | Evaluation | Evaluation gates promotion. The benchmark gate passed, and the judge win rate is 63 percent over 200 prompts: 118 wins, 16 ties and 66 for the base model, against a minimum of 55. |
| 12:50 | TrainJob manifest | Every run has its manifest: a TrainJob, labelled for the Kueue queue. |
| 12:55 | Compare runs | Compare runs puts them side by side. By model FLOPs utilisation, the preference-tuning run leads at 35.2 percent. |
| 13:04 | Promote | Fine-tune and promote: support-tone-dpo has passed its gates, so we promote it. |
| 13:09 | Model registry | The registry keeps its versions: version 1 live, and the new version 2 as a candidate. |
| 13:15 | Bring your own model | You can also bring your own weights. Each import runs its checks; this one passed all six. |
| 13:21 | Import refused | We try to import a pickle file with a config. The console hashes both files, then refuses the import: the file type and safetensors header checks fail. Only safetensors weights are accepted. |
| 13:34 | **6. Inference with vLLM and llm-d** (title card) | |
| 13:34 | Model library | Chapter 6: inference with vLLM and llm-d. The model library holds 32 models: 7 serverless, 20 NIM microservices, 10 open models and 5 of your own. |
| 13:47 | Model card | A model card gives the prices, context length, licence, and the ways to serve it: serverless, dedicated, the llm-d shared fleet, or self-managed on bare metal. |
| 13:59 | Choose a tier | New deployment. We pick one of our own registered versions, then the tier: serverless, dedicated, shared fleet or bare metal. |
| 14:12 | Plan with speculative decoding | Dedicated, with speculative decoding through an EAGLE-3 draft head. The plan recommends one H200, tensor parallel 1, one replica, for 2,555 dollars a month at 3.50 dollars per GPU-hour, on the vLLM engine. |
| 14:28 | Plan notes | The notes explain the choice: a single tenant, and speculative decoding lowers time per output token when drafts are accepted, on the same GPUs and price. |
| 14:39 | Review: chart and engine | Review names what will be applied: the vllm-endpoint chart, version 0.3.0, with vLLM v0.35.0, applied by an Argo CD Application. The values tab shows the settings. |
| 14:53 | Rendered manifests | The rendered Deployment carries the speculative decoding configuration on the vLLM command line. |
| 15:00 | Create | We name it chat-small and create it. |
| 15:04 | Shared fleet with llm-d | On the shared fleet tier, llm-d routes requests by prefix cache and load. The review renders the InferencePool, the InferenceObjective and the Helm release that apply it. |
| 15:24 | Deployment detail | chat-small is ready. With no traffic yet, time to first token shows a dash; time per output token reads 16 milliseconds at the median, 27 at p95. |
| 15:35 | Scale to zero | Autoscaling: scale to zero, with a maximum of two replicas. Saved, it reads replicas 0 to 2, and holds no GPUs when idle. |
| 15:45 | ScaledObject | Scaling is rendered as a KEDA ScaledObject. |
| 15:48 | LoRA adapters | Many fine-tuned adapters can share one base deployment. We load support-tone onto support-chat, and it shows as loaded. |
| 15:56 | Canary and promote | Endpoints carry the traffic split. support-chat runs a 10 percent canary; Promote moves it to 100 percent stable. |
| 16:04 | **7. Tokenisation: serverless tokens and the gateway** (title card) | |
| 16:04 | Serverless models | Chapter 7: tokenisation, serverless tokens and the gateway. Serverless models are shared-pool models, billed per token. |
| 16:13 | Reserved throughput | Reserved throughput holds tokens per minute: here, 5,000 tokens a minute, priced per thousand tokens per minute per hour. The API tabs show how to call it. |
| 16:23 | Playground key | The playground makes a key for this tab only. |
| 16:27 | Chat | We ask what fees apply to an international transfer. The reply streams, with its time to first token and total time measured on the page. Prompts and replies are not stored. |
| 16:38 | View code | View code gives the same call to copy. |
| 16:42 | Compare two models | Compare sends one prompt to two models at once, with the same parameters, and marks the faster. |
| 16:48 | API keys | API keys. We create one for a mobile app. The secret is shown once; the console keeps only the last four characters. |
| 16:57 | Key policy | Its policy is tighter than the project's: 120 requests and 50,000 tokens a minute, a budget of 2 million tokens a month, and two approved models. |
| 17:07 | What the gateway refuses | The gateway refuses what the policy does not allow, for example when the token budget is used up, or a model is not approved. |
| 17:15 | Routing with fallback | A route picks a model by rule. Route support sends summarising tasks to a cheaper model under 0.3 dollars per million output tokens, with a fallback; anything else goes to support-chat, falling back to a larger model. |
| 17:29 | Guardrails | Guardrails: jailbreak detection, and masking personal data on the way in and out. Saved, 3 of 6 rails are on. |
| 17:37 | Test: masking | A test prompt with a card number and an email is allowed, with both masked. |
| 17:42 | Test: blocked | A prompt that tries to override the model's instructions is blocked by jailbreak detection. |
| 17:47 | Usage per model and key | The gateway's usage shows the top models and the top keys, so you see which applications send the tokens. |
| 17:54 | Tokens from metering | On Usage and billing, tokens by model come from the metering adapter and the amounts from the billing adapter. The console does not count tokens or set prices itself. |
| 18:05 | **8. Insights** (title card) | |
| 18:05 | Gateway traffic | Chapter 8: insights. Gateway traffic: 116 requests, a cache hit rate of 94.6 percent of prompt tokens, and a 46 millisecond time to first token at the median. |
| 18:18 | Latency and goodput | Latency and goodput. 91 of 116 requests met their objectives, a goodput of 78.5 percent. Time to first token is 73 milliseconds at p95; inter-token latency is 19 at p95, against an objective of 11. |
| 18:36 | Service-level objectives | Objectives can be set per key or per tier. We set the priority tier to 500 milliseconds to first token and 30 between tokens. Goodput rises to 79.3 percent, 92 of 116. |
| 18:50 | GPU utilisation | GPU utilisation in risk-models: 16.5 GPUs held, 51.8 percent busy, 6,498 dollars of cost, of which 3,199 is idle. |
| 19:03 | Recommendations | Each resource gets a recommendation: a health check, rightsizing, or release. |
| 19:09 | One resource | analyst-notebook was busy only 0.7 of 24 GPU-hours. |
| 19:14 | Usage and billing | Usage and billing for support-assistant: 588.02 dollars over 7 days, with every chart also available as a table. |
| 19:23 | Spend by SKU | Spend by SKU shows where it went: almost all of it H200 serving. |
| 19:28 | Invoice check | The shadow invoice is rebuilt from the usage ledger and checked against the invoice: 7,086.02 dollars against 7,089.76, a difference of 3.74, or 0.05 percent, within the 0.5 percent tolerance. |
| 19:46 | Daily reconciliation | The daily reconciliation report shows its runs and their checks; the latest is reconciled within half a percent. |
| 19:53 | Budget and roles | Settings hold the project's monthly budget of 2,000 dollars, and the role bindings that decide who sees what. |
| 20:00 | Observability and security | Observability, and security and audit, appear here as services in the plan. There is no audit log or tracing screen in this build. |
| 20:09 | Operator fleet | Platform staff see the whole fleet with an operator key. Allocation is 7.6 percent and utilisation 24.1 percent, with 25.4 of 336 GPUs held. |
| 20:21 | By pool and tenant | The fleet breaks down by pool and by tenant, with token economics per pool. |
| 20:26 | Weekly report | The weekly report puts the last seven days on one printable page. |
| 20:31 | Data centre | The data centre view shows sites, racks, power and alerts. Sync from the DCIM: 3 sites, 17 racks and 64 devices, unchanged. |
| 20:41 | **9. The platform assistant, end to end** (title card) | |
| 20:42 | Plan from a request | Chapter 9: the platform assistant, end to end. From Projects, we ask it to onboard risk data into the clusters. It plans six steps, and says where we are: step 1 of 6. |
| 20:54 | Steps and what is worth knowing | The list shows each step's status; a step shows its reason when it is opened. Worth knowing lists what the assistant found: a GPU error on risk-train, and a confidential dataset to keep in a sovereign region. |
| 21:07 | Options for step 1 | For step 1, it recommends the sovereign Australian region. Risk is opened on the shared default region to show why not: data could be placed outside the country. |
| 21:18 | Go to step | Go to step opens the right page, with the suggested choice marked and a draft ready. |
| 21:25 | Commit | We make the project sovereign. It is committed, and the assistant moves on: step 1 is done, next is step 2, hold the GPU capacity. |
| 21:35 | Capacity rule | For capacity, it recommends on-demand H200, and Why opens the rule: reserve only when expected use would cost more on demand than the reservation commits you to. 792 GPU-hours last month projects to 2,409 over 3 months: 8,431.50 dollars on demand, against 49,056 for the reservation, which pays off only from 14,016 of its 17,520 hours. |
| 22:03 | Bring the data in | For bringing the data in, it recommends finishing the upload of the registered dataset, and opens the upload at the right location. |
| 22:15 | Check the upload | Check upload finds nothing there yet, so nothing is marked done. |
| 22:22 | Ask why | Ask, which option? The answer repeats the numbers and the rule, and lists its sources: the catalogue, the rate card, quotas and metering. |
| 22:33 | Reads only | The assistant reads only, and changes nothing until you commit. What you type is not stored or logged. The button keeps your place: step 2 of 6. |
| 22:43 | **10. Close: safety model and what is simulated** (title card) | |
| 22:43 | Sign-in and safety | To close. We followed the order an organisation works in: plan, sign the contract, set up projects and compute, check the forecast, then train, serve, meter, and ask the assistant. Development sign-in exists only in mock mode; real sign-in is single sign-on. |
| 23:01 | What is simulated | Everything you have seen ran against simulated back ends in the browser, with fictitious data. Usage is read through the metering adapter, and amounts through the billing adapter. Thank you for watching. |
