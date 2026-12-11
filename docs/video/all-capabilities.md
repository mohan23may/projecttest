# All capabilities: Acme AI's journey

`all-capabilities.mp4` (15 minutes 38 seconds, 1440x900, H.264 at CRF 28 with AAC 192 kbit/s, 48 kHz, 40.8 MB)
tells one customer's journey on AI Cloud. Acme AI, a fictional AI startup that rents GPUs, signs its contract, rents
bare metal, sets up a project on the platform, fine-tunes a model, serves it as inference as a service, scales, and
checks its costs. Acme's journey is played on the console's sample tenant: the screens show the build's seeded
organisation and projects, every back end is simulated in the browser, and every figure comes from the mock adapters.
The narration says so at the start, and the end card says it again.

Each chapter opens on a card with a one-line goal in Acme's voice. Each scene carries a short caption at the bottom
centre, and the chapter label stays at the bottom right.

## Chapters

| Starts at | Chapter | Scenes (start) |
|---|---|---|
| 0:00 | 1. The goal | One console for every GPU Acme rents (0:00), Infrastructure, workloads, models and inference (0:28), Bare metal, platform or a shared pool (0:42) |
| 0:59 | 2. Onboard the organisation | The contract, before anyone builds (0:59), Signed once, verifiable at any time (1:15), One sign-in for each role (1:34), In production: single sign-on (1:48), Each group gets a role, and no more (2:00), Only admins move quota (2:16), Developers build, but cannot move quota (2:24), Inference users see what they call (2:41) |
| 2:57 | 3. Rent bare metal | Whole 8-GPU servers, in minutes (2:57), Accepted against a signed report (3:19), Allocated, accepted, on a known term (3:35), See what the organisation holds (3:43), Reserve GPUs for a window (3:55), One ledger: committed, reserved, in use (4:07), Run a job on the shared queue (4:24), Fair scheduling, shared across teams (4:35) |
| 4:58 | 4. Set up a project | A project for the team, in one step (4:59), Quota set, budget visible (5:12), How busy are the GPUs, and what idle costs (5:28), Drill into one server (6:03), Memory, power and temperature per GPU (6:22), Usage, straight from metering (6:42) |
| 7:00 | 5. Train | Fine-tune with a few choices (7:01), Know the cost before you launch (7:26), A TrainJob, admitted through the queue (7:50), Watch a run as it trains (8:08), Measures that show wasted GPU time (8:37), Keep the best checkpoint (9:06), A second admin approves it (9:30) |
| 9:42 | 6. Serve with inference as a service | From registry to endpoint (9:42), A sized plan, priced from the rate card (9:54), One click to a vLLM endpoint (10:21), The Optimiser picks engine and precision (10:28), Faster tokens, same GPUs (10:52), A quantisation recipe, ready to run (11:22), Apply it as a deployment (11:30), A key for the app, shown once (11:36), Try it before the app does (11:48), Request in, answer back, through the gateway (11:57) |
| 12:10 | 7. Scale | Scale replicas with the load (12:11), One route, the right model per task (12:28), Cache reuse cuts the cost of prompts (12:50), The team asks for more GPUs (13:13), An admin approves it (13:29), Raise the quota in one place (13:41), More bare metal, on demand (13:50) |
| 13:59 | 8. Cost and governance | What was used, from metering (13:59), What is billed, checked against usage (14:22), One rate card, every product (14:48), Who holds which key (15:04), Prices only for those who spend (15:16) |
| 15:27 | Close: Bare metal → platform → inference as a service, on one platform | Bare metal, platform, inference (15:27) |

## Set-up

- Build: `web/artifact/dist`, built from `0a2fd30` with `npm run build:artifact` and served with
  `python3 -m http.server` (set `CONSOLE_URL`). The API runs in the browser at `https://api.cloud.example`; the
  harness reads facts and does its prep through it with `Bearer dev:<email>`.
- Harness: `docs/video/all-capabilities/`.
  - `rec.cjs <chapter>` records one chapter in a fresh browser (Playwright, 1440x900, a drawn cursor, the chapter card,
    a caption per scene). `rec.cjs <chapter> --test` logs facts and a screenshot per scene; `FAST=1` skips the
    narration waits.
  - `ch/<chapter>.cjs` holds the actions per scene and a `prep` step that runs before the first scene and is cut from
    the film. `ch/lib.cjs` signs out and in as another user. `ch/prep.cjs` signs the contract through the API, closes
    the guide and signs in as the organisation admin.
  - `chapters.json` holds each chapter's card (number, title, goal line). `scenes.py` holds each scene's caption and
    narration and writes `scenes.json`.
  - Each chapter is a fresh page load, so it starts from the seeded data. Chapter 7's prep creates acme-chat (through
    the optimiser) and one acme-train node through the API, so the chapter can scale them. Chapter 6's prep finds the
    serverless model that returns reasoning with a throwaway key, then deletes the key (it shows as revoked).
- Determinism: the page clock is fixed at 9 Dec 2026, 11:30 am (chapter 3 starts 30 minutes later), and
  `Math.random` and `crypto` are seeded, so the numbers are the same on every run.
- Masking: `common.cjs` masks, on screen only, the names of real companies that some screens print (a metering vendor,
  a GPU vendor in labels and manifests) and the identifiers of the sample tenant's open models, with solid blocks. The
  terms are kept base64-encoded so the harness itself names none of them. The new API key's secret is blurred in its
  dialog, and the playground key field is a password field.
- Facts: `check_facts.py raw` checks that every number the narration reads was read from the screen during the
  recording (`raw/<chapter>/log.json`). It reported no unmatched number for this cut.

## Audio

- Voice: Piper (en_US lessac voice, high-quality model) through its Python API with `normalize_audio=False`, one gain
  per clip to a -6 dBFS peak (`tts.py`; set `PIPER_VOICE` to the model file). Clips are cached by a hash of their text.
- Per chapter (`mux_ch.py`): each clip is resampled with soxr to 48 kHz, high-passed at 70 Hz and placed at its scene's
  start. No clip is sped up: every scene waits for its clip to finish.
- Whole film (`assemble.py`): the chapter videos are joined by stream copy, then a peak limiter and a two-pass linear
  loudnorm to -16 LUFS. Measured: -16.0 LUFS integrated, loudness range 3.2 LU, true peak -4.5 dBFS.

## Checks

- A frame from the card and from every scene was extracted from the final file and looked at: nothing blank, cut off
  or showing an error; the masks and the blurred secret hold.
- The harness files contain no model identifiers and no real company names.

## Not in the console, so not shown

- Contract credits: the contract view shows committed GPUs and their allocation, not credits.
- Keycloak sign-in and the extra admin sign-in check: this build runs development sign-in only. The sign-in page's
  "Real sign-in is single sign-on" is shown, and the narration says the rest is not shown.
- Inviting people one by one, and a finance viewer to sign in as: members are bound as groups (ML engineering,
  Applications), and there is no viewer user. The film adds a read-only viewer binding for a group instead.
- Slurm QOS: the queue page shows the Kueue cluster queue and its cohort, not Slurm QOS; the narration says so.
- Editing a project budget: settings show the monthly budget read-only, and the new-project form has no budget.
- Watching the newly launched run train: the clock is fixed, so acme-sft stays at step 0. A seeded run already in
  training is shown instead, and the narration says why.
- Calling acme-chat in the playground: the new endpoint is still being created, so the playground calls a model from
  the serverless pool through the same gateway with the new key. The reply is the mock adapter's, and the narration
  says so.
- A quota-increase request approved by a second admin: there is no request form. The film shows the nearest real
  flow: a developer adds demand to the capacity pipeline, the organisation admin approves it, then raises the
  project's quota in settings.
- KV-cache savings per endpoint: the gateway's prompt-caching page is shown (hit rate, cached tokens, what caching
  saved).

## Re-recording a chapter

Run these in `docs/video/all-capabilities/` with the build served (set `CONSOLE_URL`):

1. Edit `ch/<chapter>.cjs` and the chapter's lines in `scenes.py`, then run `python3 scenes.py`.
2. Run `PIPER_VOICE=<model> <piper venv>/bin/python tts.py <chapter>`.
3. Run `FAST=1 node rec.cjs <chapter> --test`, check the log for `ERR` and `missing` and the screenshots in
   `test/<chapter>/`, then run `node rec.cjs <chapter>` and `python3 check_facts.py raw`.
4. Run `python3 mux_ch.py <chapter>`.
5. Run `python3 assemble.py ../all-capabilities.mp4 goal onboard bm project train serve scale cost end`.
6. Update the timestamps here from the `.chapters.json` it writes (not committed), and check frames again.

Recorded chapters, voice clips and test output are build output and are not in the repository.

## Script

| At | Caption | Narration |
|---|---|---|
| 0:00 | One console for every GPU Acme rents | Meet Acme AI, a young AI startup. It needs GPUs to fine-tune its own model and to serve it: start small, scale on demand, and keep costs visible. This is the AI Cloud console. The organisation on screen is the console's sample tenant, standing in for Acme, every back end is simulated, and all figures come from mock adapters. The heading already answers the first question: 12 of 72 GPUs are unallocated. |
| 0:28 | Infrastructure, workloads, models and inference | Every project switches on the services it needs, in layers: infrastructure, such as bare metal and managed Kubernetes; AI workloads, such as jobs and queues; LLMOps, for models; and inference. |
| 0:42 | Bare metal, platform or a shared pool | And there are three ways to consume it. Rent whole servers and run them yourself on bare metal. Use the platform, with dedicated GPUs it operates for you. Or call a shared serverless pool and pay per token. Acme will use all three, in that order. |
| 0:59 | The contract, before anyone builds | Acme starts with a contract. Contract and capacity shows the commitment: 72 GPUs, 24 H100 and 32 H200. 60 are already allocated across 4 projects, and 12 are unallocated, ready for new projects. |
| 1:15 | Signed once, verifiable at any time | The organisation admin accepts the contract and signs it. The record shows who signed, when, and for which order, ORD-2026-0117. Verify signature checks it on the spot: signature valid, key current. Allocation and billing rest on this signed record. |
| 1:34 | One sign-in for each role | Next, the team signs in. This is a development build, so the sign-in page lists one user per role: the organisation admin, a developer in the ML engineering group, and an inference user in the Applications group. |
| 1:48 | In production: single sign-on | The page says it plainly: real sign-in is single sign-on. The single sign-on screens, and the extra check an admin passes at sign-in, are not part of this build, so the film does not show them. |
| 2:00 | Each group gets a role, and no more | Back as the admin, project settings bind groups to roles. ML engineering are developers. Applications are inference users, limited to inference and serverless. The admin adds one more binding: Applications as viewer, a read-only role. |
| 2:16 | Only admins move quota | The admin also sees the GPU quota editor for the project. Quota is where spending starts, so it stays with the admin. |
| 2:24 | Developers build, but cannot move quota | Sign in as the developer. The same settings page has no quota editor and no members form: it says that organisation admins and project admins manage members. The navigation keeps what a developer needs: data, fine-tuning, evaluation, and compute, including bare metal. |
| 2:41 | Inference users see what they call | Now the inference user. Data, fine-tuning and compute are gone from the menu. What is left leads to the model registry, deployments, the AI gateway and the playground: everything needed to call a model. |
| 2:57 | Whole 8-GPU servers, in minutes | Acme's first need is raw compute for training. In bare metal, the admin orders servers by type: H200, H100 or B200, eight GPUs to a node, counted against the project quota. We name the allocation acme-train, choose H100, pick a hardened image, scanned before use, and a reserved term of 3 months. |
| 3:19 | Accepted against a signed report | The node arrives with its hosts listed. Before billing starts, each server passes acceptance: diagnostics, all-reduce and bandwidth tests. The acceptance report is signed, and Verify signature shows it is valid and the key is current. |
| 3:35 | Allocated, accepted, on a known term | The allocation is listed with its term, reserved for 3 months, its status, allocated, and its acceptance, accepted. |
| 3:43 | See what the organisation holds | Capacity shows what the organisation holds. The GPU quota is 72 across all projects, with 40.5 held now, and holdings by region and GPU type. |
| 3:55 | Reserve GPUs for a window | For a training push next year, Acme reserves a window ahead of time: 8 H100 GPUs, for 3 months, starting on the first of January. Reserve, and the reservation is listed as active. |
| 4:07 | One ledger: committed, reserved, in use | The contract view is the capacity ledger. Committed GPUs 72, allocated 60, and in use now 42.5, which counts the acme-train node. Per project, the table splits use into clusters, workloads and direct holdings like bare metal. |
| 4:24 | Run a job on the shared queue | Not every job needs a whole server. From a training template, a distributed data-parallel job asks the queue for 2 GPUs. Run, and ddp-run is listed, running. |
| 4:35 | Fair scheduling, shared across teams | The queue shows how scheduling works: a quota of 24 H200 GPUs, with 2 of 24 admitted and running now, and priority classes from low to high. Show the Kueue manifests, and the cluster queue sits in a cohort, gpu-pool, so idle quota can be shared across teams. Slurm quality-of-service settings are not shown on this page. |
| 4:59 | A project for the team, in one step | Now the team needs a home on the platform. A new project, acme-llm, with a GPU quota of 8. Create, and it opens on its home page, which asks what you want to do, with a guided path for each goal. |
| 5:12 | Quota set, budget visible | Settings shows the project's GPU quota, 8 GPUs, and its monthly budget, none so far. The budget is shown here but not edited in this build. Below them, the same role bindings as before, and a switch for each service the project uses. |
| 5:28 | How busy are the GPUs, and what idle costs | A brand-new project has no history yet, so for metrics we look at a project that has been running for a week. GPU utilisation counts busy as DCGM's SM-active measure. 16.5 GPUs are allocated, utilisation is 51.8 percent, 1,007 of 1,944 GPU-hours were busy, and idle time cost $3,199 of $6,498, 49 percent of the cost. The page turns that into 3 recommendations: a health check, a resource to rightsize, and one to release. |
| 6:03 | Drill into one server | Open one resource, the risk-train server, 8 H200 GPUs. Utilisation 78 percent, memory used 60.7 percent, 584 watts a GPU on average, and the hottest GPU at 67.5 degrees, with one Xid error flagged for a health check. |
| 6:22 | Memory, power and temperature per GPU | Further down, every GPU now, one row each: SM activity, utilisation and tensor activity, memory used out of 141 gigabytes, power draw, temperature, and Xid errors. This is the view a platform team needs before buying more GPUs: how much of what it already holds is really busy. |
| 6:42 | Usage, straight from metering | Usage and billing says where its numbers come from: usage from the metering service, amounts from the billing platform. This week: USD 6,498.00 of spend, 792 GPU-hours, and 144 bare-metal node-hours. |
| 7:01 | Fine-tune with a few choices | Time to train. A new fine-tune: supervised fine-tuning on a base model from the catalogue. There are three ways to adapt it: a LoRA adapter, small and cheap to serve; QLoRA, on a 4-bit base for less GPU memory; or full parameters. Acme picks LoRA, and the team's training dataset. Recommended hyperparameters are filled in, and evaluation is set up before the run starts. |
| 7:26 | Know the cost before you launch | Before anything runs, the estimate: USD 0.59, or USD 9.91 per million training tokens, on 1 H200 GPU, needing 20 gigabytes of its 141, over 36 steps. Every cost line is priced by the billing service. Name the output acme-sft and launch. The run starts, at 0 of 36 steps. |
| 7:50 | A TrainJob, admitted through the queue | Under the hood, the run is a TrainJob. The manifest carries the Kueue queue name and priority, starts suspended until the queue admits it, and runs a fine-tuning trainer image on the torch-distributed runtime. Nobody on the team had to write this: the console renders it, and the platform runs it. |
| 8:08 | Watch a run as it trains | Our clock is frozen, so the new run will not move. Here is one that is already training: 44 percent, 1,000 of 2,280 steps, USD 2.49 of GPU so far against an estimate of USD 5.52. Throughput is 3.7K tokens a second, goodput 89 percent, and 49 minutes to finish. The training curves update as it goes: mean reward, loss, learning rate and gradient norm. |
| 8:37 | Measures that show wasted GPU time | A finished run shows the measures that matter: 890.6 tokens a second, model FLOPs utilisation of 25.4 percent, and goodput of just 10 percent. Where the time went explains why: 67 seconds of training against 5 minutes of start-up and 5 minutes of checkpoints. The DCGM panel shows 85 percent SM activity and 119.2 of 141 gigabytes of memory, and the insights say to act on the checkpoint saves. |
| 9:06 | Keep the best checkpoint | For another run, the checkpoints table marks the one with the lowest held-out loss. Register it. The evaluation shows a held-out loss of 0.4476, the benchmark gate passed, and a judge win rate of 67 percent over 200 prompts, against a minimum of 55. The tuned model won 126 comparisons, tied 16 and lost 58. |
| 9:30 | A second admin approves it | In the model registry the new version is a candidate. The person who registered it cannot approve it: another project admin does. Four eyes on every model that might reach production. |
| 9:42 | From registry to endpoint | Now, inference as a service. A new deployment, from Acme's own model in the registry, on the dedicated tier: reserved GPUs, single tenant, priced per GPU-hour. |
| 9:54 | A sized plan, priced from the rate card | Describe the load and the console sizes it. With n-gram speculative decoding switched on, the plan is 1 H200 GPU, tensor parallel 1, 1 replica at about 3,250 tokens a second, for USD 2,555.00 a month. The notes explain each choice: single tenant, adapters served on the same GPUs, and weights of about 16 gigabytes, so one GPU is enough. |
| 10:21 | One click to a vLLM endpoint | Name it acme-chat and create the deployment. It is being created on a vLLM endpoint. |
| 10:28 | The Optimiser picks engine and precision | For a second workload, code completion, the Optimiser recommends a set-up: the vLLM engine, 1 B200 GPU, and FP8 precision. Each choice comes with its reason: the GPU with the lowest estimated cost per million output tokens, and FP8 because it is essentially lossless. Below, every engine flag it sets, with its value and where it comes from. |
| 10:52 | Faster tokens, same GPUs | It switches on speculative decoding, n-gram lookup at 3 tokens a step, which needs no draft model. Sizing follows: 150.4 gigabytes of KV cache per replica, and 2,185 sequences at once. The cost: USD 0.49 per million output tokens, or USD 3,650.00 a month for 1 GPU, at USD 5.00 a GPU-hour from the billing platform. |
| 11:22 | A quantisation recipe, ready to run | It also gives the quantisation recipe: FP8 weights and activations, with the code to run it through the onboarding pipeline. |
| 11:30 | Apply it as a deployment | Name it acme-code and apply. The deployment is created on the dedicated tier, and ready. |
| 11:36 | A key for the app, shown once | Acme's app needs a key. In the AI gateway, create an API key, acme-app. The secret is shown once, blurred here, then only its last characters remain in the list. |
| 11:48 | Try it before the app does | In the playground, use the key for this tab only, pick a model from the shared pool, turn on token probabilities, and ask for high reasoning effort. |
| 11:57 | Request in, answer back, through the gateway | Send a message. The answer here is a mock reply, but the path is real: the key, the gateway, the model, the reasoning, and the probability of each token. Prompts and replies are not stored. |
| 12:11 | Scale replicas with the load | Traffic grows. On the acme-chat deployment, autoscaling sets the replica range: up to 4. Saved, and the plan says it holds 1 GPU when idle, and up to 4 under load, one per replica. The endpoint grows with the traffic and shrinks back on its own. |
| 12:28 | One route, the right model per task | In the gateway, a new route, acme. Summarise tasks go to acme-chat; everything else falls back to the default chain. Clients call route/acme, and the gateway picks the target. The response names the model that answered. Fallback is built in: a target over the price cap is skipped, and when no target can serve, the caller is told why. |
| 12:50 | Cache reuse cuts the cost of prompts | Prompt caching shows what reuse saves: a cache hit rate of 95.4 percent, 11.6K of 12.1K prompt tokens served from cache, saved at 25 percent of the input price, and a first token in 46 milliseconds at the median. The table breaks the hit rate down by serving resource, including Acme's dedicated endpoints. |
| 13:13 | The team asks for more GPUs | Training needs more GPUs too. There is no quota-request form in this build, so the team uses the capacity pipeline. Signed in as the developer, they add demand: Acme training nodes, 8 H200 GPUs from January, for 3 months. It is proposed. |
| 13:29 | An admin approves it | The organisation admin sees it in the pipeline, across all projects, and approves it. The stage moves to approved, by admin, and the next step, commit, turns it into capacity. |
| 13:41 | Raise the quota in one place | The admin raises that project's GPU quota from 20 to 28. Saved, with 4 GPUs left unallocated in the contract. |
| 13:50 | More bare metal, on demand | And more servers: a second allocation, acme-train-2, one H200 node, 8 GPUs, allocated and accepted. |
| 13:59 | What was used, from metering | Finally, cost and governance. Usage comes from the metering service: for the serving project this week, USD 588.02 of spend, 168 GPU-hours, and 14.2K tokens, most of them cached. That is about USD 73.50 a day, and it exports as CSV or in the FOCUS format. |
| 14:22 | What is billed, checked against usage | Amounts come from the billing service, and the console checks them. Console total USD 7,086.02, invoice total USD 7,089.76: a difference of USD 3.74, or 0.05 percent, within a tolerance of 0.5 percent. The shadow invoice lists every line by SKU, so finance can see where each amount came from. |
| 14:48 | One rate card, every product | The rate card lists a price for every product, tokens and GPU-hours alike. Page on to compute: H100 bare metal at USD 19.00 a node-hour, H200 at USD 26.00. |
| 15:04 | Who holds which key | Every API key shows who created it, when, and how much it was used in the last 30 days. And the contract keeps the history of its signing keys: the current key, which signed this contract. |
| 15:16 | Prices only for those who spend | Sign in as the inference user: usage is there, but the rate card is not. It is shown to organisation admins and to members who can create resources. |
| 15:27 | Bare metal, platform, inference | Bare metal, then the platform, then inference as a service, all on one platform, with every cost in view. That was Acme AI's journey on AI Cloud. |
