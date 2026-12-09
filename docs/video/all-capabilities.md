# All capabilities: script

`all-capabilities.mp4` (20 minutes 2 seconds, 1440x900, H.264 at CRF 28 with AAC 192 kbit/s, 48 kHz, 57.2 MB)
walks every capability of the AI Cloud console, one action at a time, on the in-browser build with its simulated back
ends and the Harbour Bank sample (a fictitious bank). The narration says plainly that the back ends are simulated. The
order follows the idea set out in the opening: start from what the projects in the pipeline will need (F,
predictability: the pipeline, the forecast against supply and its recommendations), then show each layer that delivers
it: compute and bare metal (A), training (B), inference with vLLM and llm-d (C), tokens and the gateway (D), insights
(E), then the platform assistant (G) and the close (H).

## Chapters

| Starts at | Chapter | Sub-chapters (start) |
|---|---|---|
| 0:00 | Opening: Sign-in, roles and projects | Sign-in and the simulated back end (0:00), Application user (0:18), Developer (0:29), Admin and the organisation quota (0:39), Project GPU quotas (0:46), Ask the assistant (0:53), New project (1:01), Project home (1:15), Journeys (1:20), Guide (1:31) |
| 1:44 | F. Predictability: pipeline, forecast and supply | The pipeline (1:44), Weighted by likelihood (2:19), Add demand (2:27), Forecast and shortfall (2:40), Demand against supply (3:06), The table (3:20), Scenarios (3:34), What makes up the demand (3:45), Raise the quota (3:58), Reserve, by the rule (4:09), Alternatives (4:33), Use this (4:47), Regions and sovereignty (5:03), Ask the assistant (5:14) |
| 5:30 | A. Compute and bare metal | Bare metal (5:30), Order servers (5:43), Signed acceptance (5:51), GPU instance (6:00), Managed Kubernetes (6:09), Managed Slurm (6:21), Batch job (6:32), Training templates (6:39), Queues (6:45), Workspaces (6:56), Confidential AI (7:04) |
| 7:14 | B. Training (LLMOps) | Datasets (7:14), Add a dataset (7:24), Upload (7:31), Validated (7:39), Retrieval collections (7:43), Ingest (7:52), Search (7:56), Fine-tunes (8:08), Objectives (8:17), Base model and method (8:27), Estimate (8:36), Launch (8:51), Measures (8:56), Where the time went (9:15), Training curves (9:28), Checkpoints (9:34), Evaluation (9:43), TrainJob manifest (9:57), Compare runs (10:02), Promote (10:11), Model registry (10:16), Bring your own model (10:22), Import refused (10:28) |
| 10:41 | C. Inference with vLLM and llm-d | Model library (10:42), Model card (10:55), Choose a tier (11:06), Plan with speculative decoding (11:20), Plan notes (11:37), Review: chart and engine (11:47), Rendered manifests (12:02), Create (12:08), Shared fleet with llm-d (12:12), Deployment detail (12:33), Scale to zero (12:44), ScaledObject (12:54), LoRA adapters (12:57), Canary and promote (13:05) |
| 13:13 | D. Tokenisation: serverless tokens and the gateway | Serverless models (13:14), Reserved throughput (13:22), Playground key (13:32), Chat (13:36), View code (13:47), Compare two models (13:51), API keys (13:57), Key policy (14:06), What the gateway refuses (14:16), Routing with fallback (14:24), Guardrails (14:38), Test: masking (14:46), Test: blocked (14:50), Usage per model and key (14:56), Tokens from metering (15:03) |
| 15:13 | E. Insights | Gateway traffic (15:14), Latency and goodput (15:27), Service-level objectives (15:44), GPU utilisation (15:58), Recommendations (16:11), One resource (16:17), Usage and billing (16:23), Spend by SKU (16:32), Invoice check (16:37), Daily reconciliation (16:51), Budget and roles (16:58), Observability and security (17:04), Operator fleet (17:13), By pool and tenant (17:26), Weekly report (17:31), Data centre (17:35) |
| 17:46 | G. The platform assistant, end to end | Plan from a request (17:47), Steps and what is worth knowing (17:58), Options for step 1 (18:09), Go to step (18:19), Commit (18:26), Capacity rule (18:36), Bring the data in (19:03), Check the upload (19:16), Ask why (19:23), Reads only (19:33) |
| 19:44 | H. Close: safety model and what is simulated | Sign-in and safety (19:44), What is simulated (19:50) |

Each chapter opens on a full-screen title card ("Chapter F", its title, "simulated back ends") for about 3 seconds, and
carries a caption at the bottom right with its letter and title throughout.

## Set-up

- Build: `web/artifact/dist` built from `ce4d694` (the capacity forecast) with `npm run build:artifact`, served with
  `python3 -m http.server 8790` from that directory. The API runs in the browser at `https://api.cloud.example`; the
  harness reads facts through it with `Bearer dev:admin@harbourbank.test`.
- Chapters F and B were recorded on that build. The opening and A, C, D, E, G and H were recorded on the build from
  `bfb216c` before the forecast landed. Each was then run again on the `ce4d694` build in test mode, and every fact it
  reads was compared. Every narrated number and label is the same. What differs is only what the narration does not
  read: generated ids, key suffixes, an acceptance signature, the playground's live latency, and one utilisation
  figure in the operator's weekly report. B's seeded training measures changed with the build (for example MFU 23.7%
  became 25.3%), so B was re-recorded with its narration updated. The forecast's change of the H100 quota from 16 to
  24 is not read in any other chapter.
- Harness: `docs/video/all-capabilities/`. `rec.cjs <chapter>` records one chapter in a fresh browser (Playwright,
  1440x900, a drawn cursor that shrinks on every press). Each chapter is a fresh page load, so the sample data is as the
  build seeds it at the start of every chapter. `ch/<chapter>.cjs` holds the actions per scene; `scenes.py` holds the
  narration and writes `scenes.json`.
- Determinism: the page clock is fixed at 9 Dec 2026, 11:30 am (Playwright fixed time; timers keep running), and
  `Math.random`, `crypto.getRandomValues` and `crypto.randomUUID` are seeded, so the sample numbers are the same on every
  run. Chapters A and F move the fixed clock 30 minutes on before they start, so the seeded cluster lab-k8s (8 x H200 in
  platform-lab) has finished provisioning. With the clock frozen at load it stays provisioning. Slurm and the queues
  then refuse it, and the forecast leaves out its run rate: H200 is then short only from Feb 2027, by 1 GPU.
- Facts: every number and label the narration reads was read from the screen or the in-page API in a test run
  (`rec.cjs <chapter> --test`, which logs them and screenshots each scene), and again during the recording, and matched.
  Chapter F stops on a mismatch for the shortfall banner, the forecast table's February row and the reservation's
  amounts. The playground chat's time to first token and total time are measured live in the browser and differ between
  runs, so the narration does not read them.
- Everything is done on camera:
  - In the opening, signing in as each role and creating fraud-lab.
  - In F, adding a demand item (Document scanning batch, 2 x H100, proposed), switching scenarios and the table, and
    Use this on the reservation. The reservation is left as a draft and not reserved. Then a question to the assistant.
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
  clip to a -6 dBFS peak (`tts.py`; set `PIPER_VOICE` to the model file). Loudest clip: -6.02 dBFS.
- Per chapter (`mux_ch.py`): each clip is resampled with soxr to 48 kHz, high-passed at 70 Hz and placed at its scene's
  start. No clip is sped up: the largest tempo is 1.00 against a limit of 1.04, because every scene waits for its clip
  to finish.
- Whole film (`assemble.py`): the chapter videos are joined by stream copy and the voice tracks concatenated. Then
  comes a two-pass loudnorm to -16 LUFS / -1.5 dBTP, and AAC 192 kbit/s at 48 kHz.
  - A peak limiter (`alimiter`, ceiling 0.32, 5 ms attack) sits before loudnorm.
  - Without it, the speech's peak-to-loudness ratio is too large for a linear gain to reach -16 LUFS under -1.5 dBTP,
    and loudnorm quietly falls back to dynamic mode.
  - With it, the second pass reports `linear`.

## Checks

| Check | Result |
|---|---|
| Integrated loudness (ebur128) | -16.0 LUFS |
| True peak (ebur128) | -4.7 dBTP (below -1) |
| Loudness range | 3.6 LU |
| Loudest source clip | -6.02 dBFS (none above -6) |
| loudnorm second pass | {p2['normalization_type']}, {p2['output_i']} LUFS, {p2['output_tp']} dBTP |
| Largest speed-up | none (tempo 1.00 everywhere) |
| Video | 1440x900, H.264 CRF 28, 25 fps; {d:.2f} s, audio {d:.2f} s |
| Size | 57.2 MB |
| Frames | checked at least every 20 s over the whole film, and every 7 to 10 s per chapter |
| Sync | all 128 presses fall inside their own scene. At key presses the frame shows the cursor on the button as the narration names it: Use this at 4:48, Verify signature at 5:55, Make project sovereign at 18:28 |
| Errors | none: no scene threw, no locator was missing, no fact mismatched |

## Not shown, and why

- **Committing the reservation**: Use this fills in the form, and the narration says nothing is reserved until
  someone presses Reserve. Committing it would change the forecast for the rest of the chapter.
- **Planner sizing and cost review as their own steps**: the deployment plan's sizing is shown in C. The cost review is
  an assistant workflow; G shows the assistant's capacity rule, and F its forecast workflow.
- **The audit log of pipeline changes**: there is no audit log or observability screen in this build. Observability,
  and Security and audit, appear only as project services, and the narration says so.
- **P/D disaggregation and expert parallel**: they exist only in chart values files, untested on hardware, and the
  console does not offer them, so they are not claimed. Speculative decoding (EAGLE-3) and the llm-d shared tier are
  shown because the wizard offers them and the review renders them.
- **Deploying an open model straight from the library**: Create refuses it with `register_first` (register the
  version first), so the dedicated deployment uses a registered version of our own.
- **Confidential AI**: shown as "not available yet" (it waits on a partner), as the console says.
- **The playground's measured latency**: shown on screen but not read out, because it varies per run.

## Product observations (fixed after this recording)

The recording shows the console before these fixes; docs/TEST-SCENARIO.md D6 walks each one.

- The forecast now counts ordered capacity in full from the order: a cluster still provisioning (or bare metal awaiting
  acceptance) is in the run rate, and a line under the callout says "Includes 16 GPUs still provisioning". The
  shortfall reads 9 GPUs from Jan 2027 both while lab-k8s provisions and after it is ready.
- The managed clusters table has a Status column (provisioning with "ready in ~N min", ready, error). Queues and
  Templates show a note with the time left instead of a red `cluster_not_ready` box, and their actions wait.
- The shortfall callout follows the GPU type toggle; H100 reads "No shortfall for H100 in this horizon."
- The assistant's forecast workflow says "4 demand items across 3 projects (1 in this project; …)".
- The training template form's hints are its defaults (1 node, 2 GPUs per node), and the card says what the queue is
  asked for.
- An open model from the library deploys from the library's approved version; a model outside the library is stopped
  at the first step with **Register this model**.
- The invoice check rounds both totals to the cent and uses the reconciliation's tolerance rule (0.5% of the larger
  total), so both agree; the tolerance and the difference are shown.
- Token economics shows "Too little traffic to compare" under 100,000 output tokens, with the figure in a tooltip.
- A new project's journeys count only its own resources (not a namespace on a shared cluster), and the Guide's next best
  step follows the journey on screen.
- The GPU quota field takes no leading zero and may be empty while typing.
- Training measures are seeded from the run, so they are the same on every load of the demo.

## Re-recording a chapter

The chapters are recorded, voiced and muxed one at a time. To change one, run these in `docs/video/all-capabilities/`
with the build served on port 8790:

1. Edit `ch/<chapter>.cjs` and the chapter's narration in `scenes.py`, then run `python3 scenes.py`.
2. Run `PIPER_VOICE=<model> <piper venv>/bin/python tts.py <chapter>`.
3. Run `node rec.cjs <chapter> --test`. Check the log for `ERR`, `MISMATCH` and `missing`, and check the screenshots.
   Then run `node rec.cjs <chapter>`.
4. Run `python3 mux_ch.py <chapter>`.
5. Run `python3 assemble.py ../all-capabilities.mp4 open f a2 b c d e g h`.
6. Update the timestamps here from the `.chapters.json` it writes, and run the checks again.

The recorded chapters (`chapters/`) and the voice clips (`audio/`) are build output and are not in the repository.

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
| 1:44 | **F. Predictability: pipeline, forecast and supply** (title card) | |
| 1:44 | The pipeline | Chapter F: predictability. Start from what the projects in the pipeline will need. Capacity, Pipeline lists GPU work that is planned but not running yet, across all projects. The evaluation cluster: 8 H100s for platform-lab, committed, at 100 percent. The support-chat expansion: 8 H200s for support-assistant, approved, at 80. Quarterly model retraining: 16 H200s for risk-models, proposed, at 50. And a fraud detection model: 8 H100s, still an idea, at 20. |
| 2:19 | Weighted by likelihood | The forecast weights each item by its likelihood. Organisation admins approve ideas and proposals, and commit approved items. |
| 2:27 | Add demand | Project members can add demand. A document scanning batch: 2 H100s from February 2027, for 2 months. Saved, it joins the pipeline as proposed, at 50 percent. |
| 2:40 | Forecast and shortfall | The forecast takes a scenario, likely; a horizon, 6 months; and a GPU type, H200. The banner: H200 runs short from January 2027 in Sydney. P50 demand is 32.4 GPUs, P90 34, against a supply of 32 set by the GPU quota. 9 more GPUs are needed at the peak in February, and it is short in 5 of the 6 months. |
| 3:06 | Demand against supply | The chart draws the P50 demand, the band up to P90, the demand from committed items alone, and the supply: reserved capacity plus on-demand headroom within the quota. Short months are shaded, with their labels in red. |
| 3:20 | The table | Show table gives the same numbers. In February, today's run rate of 26 plus 14.4 from the pipeline makes a P50 of 40.4, and a P90 of 50, against a supply of 32: 8.4 short. |
| 3:34 | Scenarios | With committed items only, H200 is not short. All ideas adds the fraud model, but that is on H100, so for H200 it reads the same as likely. |
| 3:45 | What makes up the demand | What makes up the demand in January: today's metered run rate, 16 in risk-models and 8 in platform-lab; the support-chat expansion, weighted to 6.4; and support-assistant's own run rate of 2. |
| 3:58 | Raise the quota | Then the recommendations. Raise the H200 quota from 32 to 41, which covers the P50 peak of 40.4. A quota is a limit, not a charge. |
| 4:09 | Reserve, by the rule | Reserve 8 H200s from January 2027 for 5 months, by the same rule the assistant uses. The forecast puts 29,200 GPU-hours on them: 102,200 dollars on demand, against 81,760 committed for the reservation, which pays off from 23,360 of those hours. So reserving costs less. |
| 4:33 | Alternatives | The alternatives: rightsize the idle risk-batch cluster, which frees 6 GPUs; or reserve H100 for the evaluation cluster, where the rule cannot be applied, because the rate card has no reserved H100 price. |
| 4:47 | Use this | Use this opens Quotas and reservations with the form filled in: Sydney, H200, 8 GPUs, 5 months, from 1 January 2027, each marked as suggested. Nothing is reserved until someone presses Reserve, and we don't. |
| 5:03 | Regions and sovereignty | Regions and sovereignty: Sydney and Melbourne are sovereign eligible; Seoul is partner capacity, in preview. A project is made sovereign here, as the assistant does in chapter G. |
| 5:14 | Ask the assistant | The assistant takes the same question: will we have enough H200s for the projects in the pipeline? The pipeline is reviewed and the forecast run, so it is on step 4 of 6, choosing an action, with the forecast's recommendations as its options. |
| 5:30 | **A. Compute and bare metal** (title card) | |
| 5:30 | Bare metal | Chapter A: compute and bare metal, the first layer that delivers capacity. Bare metal is whole GPU servers on your own network overlay, with hardened images, billed per node-hour from acceptance. |
| 5:43 | Order servers | We order one H100 node of eight GPUs, called train-pool, with a hardened image. The allocation opens straight away. |
| 5:51 | Signed acceptance | Billing starts only after acceptance. The acceptance report is signed, and Verify signature confirms it: signature valid. |
| 6:00 | GPU instance | For smaller work, GPU instances offer whole or fractional GPUs. analysis-gpu takes half an H100, at 2.75 dollars per GPU-hour. |
| 6:09 | Managed Kubernetes | Managed Kubernetes clusters come from the catalogue's shapes. train-k8s uses the small H200 shape, one node of eight GPUs, in the Sydney region, on Kubernetes 1.32. |
| 6:21 | Managed Slurm | Slurm runs on your Kubernetes capacity, with a login node and a shared filesystem. The cluster hpc on lab-k8s is ready, with one node of eight H200 GPUs. |
| 6:32 | Batch job | A batch script goes in as risk-sim, and waits in the queue as pending. |
| 6:39 | Training templates | Training templates start a ready-made job. ddp-pretrain is running, on two H200 GPUs. |
| 6:45 | Queues | Kueue admits jobs when the project's GPU quota has room, higher priority first. The queue shows 2 GPUs admitted of 24, and the Kueue manifests behind it. |
| 6:56 | Workspaces | Workspaces are JupyterLab servers. analyst-notebook runs on a one-GPU profile, which counts against the quota while it runs. |
| 7:04 | Confidential AI | Confidential AI, GPU enclaves with attestation, is in the plan but shows as not available yet. The console says so rather than pretending. |
| 7:14 | **B. Training (LLMOps)** (title card) | |
| 7:14 | Datasets | Chapter B: training. In the support-assistant project, Data holds the training datasets. Validation keeps counts and line numbers, never content. |
| 7:24 | Add a dataset | A dataset can be registered from the project's object storage prefix, or uploaded as a file. |
| 7:31 | Upload | We upload card-disputes, 64 chats, classified confidential. |
| 7:39 | Validated | Validation reports it ready: 64 training examples. |
| 7:43 | Retrieval collections | Retrieval collections chunk, embed and store documents per project, for retrieval-augmented generation. Here is card-policies. |
| 7:52 | Ingest | We ingest a short policy note. |
| 7:56 | Search | Then search: how long does an international transfer take? The note comes back with a score of 0.040: transfers cost 10 dollars and most arrive in 1 to 3 business days. |
| 8:08 | Fine-tunes | Fine-tune lists the project's runs: a reinforcement run still training, a QLoRA run ready to promote, and a preference-tuning run. |
| 8:17 | Objectives | A new fine-tune starts from the objective: supervised fine-tuning, preference tuning, reinforcement fine-tuning, distillation, continued pre-training or vision-language. |
| 8:27 | Base model and method | Then the base model and the method: LoRA, QLoRA or full parameter, and the training dataset. |
| 8:36 | Estimate | Before launch, the estimate: 58 cents, for 0.17 GPU-hours of H200 training at 3.50 dollars each, about 12 steps over 57 training rows. Prices come from the billing rate card. |
| 8:51 | Launch | Launch, and support-sft-v2 is queued as a training job. |
| 8:56 | Measures | A finished 70-billion-parameter QLoRA run shows its measures: 885.6 tokens per second, model FLOPs utilisation of 25.3 percent, 250.1 of 989 teraflops, and a goodput of 10 percent, 67 seconds productive out of 11 minutes. |
| 9:15 | Where the time went | Where the time went explains the low goodput: start-up and checkpoints took most of the wall time. The formulas are on the page, and the insights say what to change: save checkpoints less often, and cache the image and weights. |
| 9:28 | Training curves | The preference-tuning run shows its training curves: reward margin and preference accuracy. |
| 9:34 | Checkpoints | Its checkpoints carry the held-out loss. Step 200 has the lowest, 0.4033, and we register it. |
| 9:43 | Evaluation | Evaluation gates promotion. The benchmark gate passed, and the judge win rate is 63 percent over 200 prompts: 118 wins, 16 ties and 66 for the base model, against a minimum of 55. |
| 9:57 | TrainJob manifest | Every run has its manifest: a TrainJob, labelled for the Kueue queue. |
| 10:02 | Compare runs | Compare runs puts them side by side. By model FLOPs utilisation, the preference-tuning run leads at 36.1 percent. |
| 10:11 | Promote | Fine-tune and promote: support-tone-dpo has passed its gates, so we promote it. |
| 10:16 | Model registry | The registry keeps its versions: version 1 live, and the new version 2 as a candidate. |
| 10:22 | Bring your own model | You can also bring your own weights. Each import runs its checks; this one passed all six. |
| 10:28 | Import refused | We try to import a pickle file with a config. The console hashes both files, then refuses the import: the file type and safetensors header checks fail. Only safetensors weights are accepted. |
| 10:41 | **C. Inference with vLLM and llm-d** (title card) | |
| 10:42 | Model library | Chapter C: inference with vLLM and llm-d. The model library holds 32 models: 7 serverless, 20 NIM microservices, 10 open models and 5 of your own. |
| 10:55 | Model card | A model card gives the prices, context length, licence, and the ways to serve it: serverless, dedicated, the llm-d shared fleet, or self-managed on bare metal. |
| 11:06 | Choose a tier | New deployment. We pick one of our own registered versions, then the tier: serverless, dedicated, shared fleet or bare metal. |
| 11:20 | Plan with speculative decoding | Dedicated, with speculative decoding through an EAGLE-3 draft head. The plan recommends one H200, tensor parallel 1, one replica, for 2,555 dollars a month at 3.50 dollars per GPU-hour, on the vLLM engine. |
| 11:37 | Plan notes | The notes explain the choice: a single tenant, and speculative decoding lowers time per output token when drafts are accepted, on the same GPUs and price. |
| 11:47 | Review: chart and engine | Review names what will be applied: the vllm-endpoint chart, version 0.3.0, with vLLM v0.35.0, applied by an Argo CD Application. The values tab shows the settings. |
| 12:02 | Rendered manifests | The rendered Deployment carries the speculative decoding configuration on the vLLM command line. |
| 12:08 | Create | We name it chat-small and create it. |
| 12:12 | Shared fleet with llm-d | On the shared fleet tier, llm-d routes requests by prefix cache and load. The review renders the InferencePool, the InferenceObjective and the Helm release that apply it. |
| 12:33 | Deployment detail | chat-small is ready. With no traffic yet, time to first token shows a dash; time per output token reads 16 milliseconds at the median, 27 at p95. |
| 12:44 | Scale to zero | Autoscaling: scale to zero, with a maximum of two replicas. Saved, it reads replicas 0 to 2, and holds no GPUs when idle. |
| 12:54 | ScaledObject | Scaling is rendered as a KEDA ScaledObject. |
| 12:57 | LoRA adapters | Many fine-tuned adapters can share one base deployment. We load support-tone onto support-chat, and it shows as loaded. |
| 13:05 | Canary and promote | Endpoints carry the traffic split. support-chat runs a 10 percent canary; Promote moves it to 100 percent stable. |
| 13:13 | **D. Tokenisation: serverless tokens and the gateway** (title card) | |
| 13:14 | Serverless models | Chapter D: tokenisation, serverless tokens and the gateway. Serverless models are shared-pool models, billed per token. |
| 13:22 | Reserved throughput | Reserved throughput holds tokens per minute: here, 5,000 tokens a minute, priced per thousand tokens per minute per hour. The API tabs show how to call it. |
| 13:32 | Playground key | The playground makes a key for this tab only. |
| 13:36 | Chat | We ask what fees apply to an international transfer. The reply streams, with its time to first token and total time measured on the page. Prompts and replies are not stored. |
| 13:47 | View code | View code gives the same call to copy. |
| 13:51 | Compare two models | Compare sends one prompt to two models at once, with the same parameters, and marks the faster. |
| 13:57 | API keys | API keys. We create one for a mobile app. The secret is shown once; the console keeps only the last four characters. |
| 14:06 | Key policy | Its policy is tighter than the project's: 120 requests and 50,000 tokens a minute, a budget of 2 million tokens a month, and two approved models. |
| 14:16 | What the gateway refuses | The gateway refuses what the policy does not allow, for example when the token budget is used up, or a model is not approved. |
| 14:24 | Routing with fallback | A route picks a model by rule. Route support sends summarising tasks to a cheaper model under 0.3 dollars per million output tokens, with a fallback; anything else goes to support-chat, falling back to a larger model. |
| 14:38 | Guardrails | Guardrails: jailbreak detection, and masking personal data on the way in and out. Saved, 3 of 6 rails are on. |
| 14:46 | Test: masking | A test prompt with a card number and an email is allowed, with both masked. |
| 14:50 | Test: blocked | A prompt that tries to override the model's instructions is blocked by jailbreak detection. |
| 14:56 | Usage per model and key | The gateway's usage shows the top models and the top keys, so you see which applications send the tokens. |
| 15:03 | Tokens from metering | On Usage and billing, tokens by model come from the metering adapter and the amounts from the billing adapter. The console does not count tokens or set prices itself. |
| 15:13 | **E. Insights** (title card) | |
| 15:14 | Gateway traffic | Chapter E: insights. Gateway traffic: 116 requests, a cache hit rate of 94.6 percent of prompt tokens, and a 46 millisecond time to first token at the median. |
| 15:27 | Latency and goodput | Latency and goodput. 91 of 116 requests met their objectives, a goodput of 78.5 percent. Time to first token is 73 milliseconds at p95; inter-token latency is 19 at p95, against an objective of 11. |
| 15:44 | Service-level objectives | Objectives can be set per key or per tier. We set the priority tier to 500 milliseconds to first token and 30 between tokens. Goodput rises to 79.3 percent, 92 of 116. |
| 15:58 | GPU utilisation | GPU utilisation in risk-models: 16.5 GPUs held, 51.8 percent busy, 6,498 dollars of cost, of which 3,199 is idle. |
| 16:11 | Recommendations | Each resource gets a recommendation: a health check, rightsizing, or release. |
| 16:17 | One resource | analyst-notebook was busy only 0.7 of 24 GPU-hours. |
| 16:23 | Usage and billing | Usage and billing for support-assistant: 588.02 dollars over 7 days, with every chart also available as a table. |
| 16:32 | Spend by SKU | Spend by SKU shows where it went: almost all of it H200 serving. |
| 16:37 | Invoice check | The shadow invoice is rebuilt from the usage ledger and checked against the invoice: 7,086.02 dollars against 7,089.76, a difference the check marks as a mismatch. |
| 16:51 | Daily reconciliation | The daily reconciliation report shows its runs and their checks; the latest is reconciled within half a percent. |
| 16:58 | Budget and roles | Settings hold the project's monthly budget of 2,000 dollars, and the role bindings that decide who sees what. |
| 17:04 | Observability and security | Observability, and security and audit, appear here as services in the plan. There is no audit log or tracing screen in this build. |
| 17:13 | Operator fleet | Platform staff see the whole fleet with an operator key. Allocation is 7.6 percent and utilisation 24.1 percent, with 25.4 of 336 GPUs held. |
| 17:26 | By pool and tenant | The fleet breaks down by pool and by tenant, with token economics per pool. |
| 17:31 | Weekly report | The weekly report puts the last seven days on one printable page. |
| 17:35 | Data centre | The data centre view shows sites, racks, power and alerts. Sync from the DCIM: 3 sites, 17 racks and 64 devices, unchanged. |
| 17:46 | **G. The platform assistant, end to end** (title card) | |
| 17:47 | Plan from a request | The platform assistant, end to end. From Projects, we ask it to onboard risk data into the clusters. It plans six steps, and says where we are: step 1 of 6. |
| 17:58 | Steps and what is worth knowing | Each step says why it is done or still to do. Worth knowing lists what it found: a GPU error on risk-train, and a confidential dataset to keep in a sovereign region. |
| 18:09 | Options for step 1 | For step 1, it recommends the sovereign Australian region, and explains the risk of the shared default region, where data could be placed outside the country. |
| 18:19 | Go to step | Go to step opens the right page, with the suggested choice marked and a draft ready. |
| 18:26 | Commit | We make the project sovereign. It is committed, and the assistant moves on: step 1 is done, next is step 2, hold the GPU capacity. |
| 18:36 | Capacity rule | For capacity, it recommends on-demand H200. The rule: reserve only when expected use would cost more on demand than the reservation commits you to. 792 GPU-hours last month projects to 2,409 over 3 months: 8,431.50 dollars on demand, against 49,056 for the reservation, which pays off only from 14,016 of its 17,520 hours. |
| 19:03 | Bring the data in | For bringing the data in, it recommends finishing the upload of the registered dataset, and opens the upload at the right location. |
| 19:16 | Check the upload | Check upload finds nothing there yet, so nothing is marked done. |
| 19:23 | Ask why | Ask, which option? The answer repeats the numbers and the rule, and lists its sources: the catalogue, the rate card, quotas and metering. |
| 19:33 | Reads only | The assistant reads only, and changes nothing until you commit. What you type is not stored or logged. The button keeps your place: step 2 of 6. |
| 19:44 | **H. Close: safety model and what is simulated** (title card) | |
| 19:44 | Sign-in and safety | To close: development sign-in exists only in mock mode. Real sign-in is single sign-on. |
| 19:50 | What is simulated | Everything you have seen ran against simulated back ends in the browser, with fictitious data. Usage is read through the metering adapter, and amounts through the billing adapter. Thank you for watching. |
