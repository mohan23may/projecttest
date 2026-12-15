# All capabilities: Harbour Bank on AI Cloud

`all-capabilities.mp4` (18 minutes 46 seconds, 1440x900, H.264 at CRF 28 with AAC 192 kbit/s, 48 kHz,
48.6 MB) follows one customer, Harbour Bank, the console's sample tenant, from its goal to cost, governance, its commercial plan and models from other inference clouds. The
narration, captions and cards name only what the screen shows. Every back end is simulated in the browser, and the
narration says once, at the start, that every figure comes from mock adapters.

Each chapter opens on a card in three lines: "Chapter N · Title", the objective in Harbour Bank's voice, and the outcome
that is true at the end of the chapter. The card is read out. Each scene carries a short caption at the bottom centre,
and every chapter ends on an "Outcome:" caption. Chapter 11 is a card that recaps each chapter's outcome in one line.

## Chapters

| Starts at | Chapter | Objective | Outcome | Scenes (start) |
|---|---|---|---|---|
| 0:00 | Chapter 0 · The goal | We want to run our AI workloads on rented GPUs, through bare metal, a platform or inference as a service, with costs and access under control. | We know the three offers, and where each one lives in the console. | Harbour Bank on AI Cloud (0:18), Services, chosen per project (0:30), Bare metal, platform, inference as a service (0:39), Outcome: three offers, one console (1:02) |
| 1:08 | Chapter 1 · Organisation | We want a signed contract for our GPU capacity, and our organisation set up around it. | The contract is signed and verified: 72 GPUs committed, 60 allocated, 12 free for new projects. | The contract and its GPUs (1:26), Sign it, then verify it (1:47), Terms of the order (2:01), Regions and sovereignty (2:10), Outcome: contract signed, 12 GPUs unallocated (2:22) |
| 2:30 | Chapter 2 · Roles and responsibilities | We want everyone to sign in once and see only what their role needs. | Admins, developers and inference users each get their own view. | One sign-in page (2:44), Real sign-in is single sign-on (2:58), Roles are given to groups (3:07), The admin sets the GPU quota (3:26), A developer builds, but cannot change quota (3:33), An inference user calls models (3:49), Outcome: each role sees only what it needs (3:59) |
| 4:03 | Chapter 3 · Bare metal | We want whole GPU servers for training, and capacity we can count on. | An 8-GPU node is accepted, 8 H100 GPUs are reserved from January, and jobs run through a shared queue. | Order whole GPU servers (4:20), Accepted before billing starts (4:38), Allocated and accepted (4:51), Quotas and holdings (4:59), Reserve GPUs for a window (5:09), The capacity ledger (5:22), A job on the shared queue (5:36), Kueue queue and cohort (5:47), Outcome: 8 × H100 reserved from 1 Jan (6:01) |
| 6:10 | Chapter 4 · Projects | We want a project for each team, with a quota, and a clear view of how busy our GPUs are. | A new project has an 8-GPU quota, and utilisation, memory, power and usage are measured. | A project in one step (6:27), Quota and budget (6:37), How busy the GPUs are (6:43), One server in detail (7:07), Memory and power per GPU (7:21), Usage from metering (7:30), Outcome: harbour-llm, with an 8-GPU quota (7:47) |
| 7:54 | Chapter 5 · Training | We want to fine-tune a model on our own data, and keep only results that pass our checks. | A fine-tune is launched, and the best checkpoint is registered for a second approver. | Choose the method (8:09), Know the cost before launch (8:25), A TrainJob through the queue (8:41), A run in training (8:50), Measures that matter (9:06), Register the best checkpoint (9:25), A second admin approves (9:41), Outcome: model registered, awaiting approval (9:49) |
| 9:56 | Chapter 6 · Inference | We want our model behind an endpoint, sized and priced for our traffic, and called with a key. | Two dedicated endpoints are created, and an inference key works in the playground. | From the registry to an endpoint (10:12), Sized and priced (10:22), Create the endpoint (10:36), The Optimiser recommends (10:45), Speculative decoding and cost (10:53), Quantisation recipe (11:12), Apply it (11:20), An inference key, shown once (11:26), Try it in the playground (11:36), A request through the gateway (11:45), Outcome: endpoints live, key working (11:53) |
| 11:59 | Chapter 7 · Scale | As traffic and training grow, we want more capacity without losing control. | Replicas scale up to 4, an approved demand lifts the quota from 20 to 28, and a second node is allocated. | Scale replicas with load (12:16), Route each task (12:25), Savings from the prompt cache (12:37), A developer asks for GPUs (12:54), The admin approves (13:09), Quota from 20 to 28 (13:21), One more node (13:28), Outcome: risk-models quota is 28 GPUs (13:36) |
| 13:43 | Chapter 8 · Cost and governance | We want to see what we used, what we are billed, and who holds which key. | Usage, invoices, prices and keys are on record, and prices are shown only to the roles that spend. | What was used (13:59), What was billed (14:19), Prices, per product (14:38), Who holds which key (14:52), Prices only for those who spend (15:02), Outcome: usage, bills, prices and keys on record (15:12) |
| 15:19 | Chapter 9 · Commercial and Rafay | We want a plan that matches what we bought, and to know which screens come from Rafay. | Harbour Bank's Growth plan is approved by a second person, priority is outside the plan, and Rafay's screens are labelled. | The commercial team's view (15:37), Propose a plan (15:47), A second person approves (15:57), The customer sees its plan (16:05), Rafay screens are labelled (16:15), Outcome: plan approved, Rafay screens labelled (16:23) |
| 16:33 | Chapter 10 · Inference clouds | We want to call models from other inference clouds, with our usual key, only once our provider approves it. | Fireworks AI is connected without a key in the console, Harbour Bank is approved by a second person, and it calls ext/fw/chat-large through the same gateway. | Connect an inference cloud (16:55), Ask for a customer's access (17:10), A second person approves (17:19), The customer sees the model (17:27), Same key, same gateway (17:39), Outcome: an external model, approved per customer (17:50) |
| 18:02 | Chapter 11 · Close | Recap of every outcome. |  |  |

## Set-up

- Build: `web/artifact/dist`, built from `0a2fd30` with `npm run build:artifact`, served with `python3 -m http.server`
  on a free port (set `CONSOLE_URL`). The API runs in the browser at `https://api.cloud.example`; the harness does its
  prep through it with `Bearer dev:<email>`.
- Harness: `docs/video/all-capabilities/`.
  - `rec.cjs <chapter>` records one chapter in a fresh browser (Playwright, 1440x900, a drawn cursor, the chapter card as
    a scene of its own, a caption per scene). `rec.cjs <chapter> --test` logs facts and a screenshot per scene; `FAST=1`
    skips the narration waits. During every scene it samples the text on the screen every half second (the overlays
    left out; for the card scene, the card) into `log.json`.
  - `ch/<chapter>.cjs` holds the actions per scene, including the closing `outcome` scene, and a `prep` step that runs
    before the card and is cut from the film. `ch/lib.cjs` signs out and in as another user. `ch/prep.cjs` signs the
    contract through the API, closes the guide and signs in as the organisation admin.
  - `chapters.json` holds each card (number, title, objective, outcome; the close holds the recap). `scenes.py` holds each
    scene's caption and narration, reads each card's narration from `chapters.json`, and writes `scenes.json`.
  - Each chapter is a fresh page load, so it starts from the seeded data. Chapter 7's prep creates harbour-chat (through
    the optimiser) and one harbour-train node through the API. Chapter 6's prep finds the serverless model that returns
    reasoning with a throwaway key and then revokes it (it shows as revoked in the key list).
  - Resources the film creates are named harbour-*: harbour-train, harbour-llm, harbour-sft, harbour-chat, harbour-code,
    harbour-app, route/harbour, Harbour training nodes and harbour-train-2.
- Determinism: the page clock is fixed at 9 Dec 2026, 11:30 am (chapter 3 starts 30 minutes later), and
  `Math.random` and `crypto` are seeded, so the numbers are the same on every run.
- Masking: `common.cjs` masks, on screen only, the names of real companies that some screens print (a GPU vendor in labels
  and manifests) and the identifiers of the sample tenant's open models, with solid blocks. The
  terms are kept base64-encoded so that the harness itself names none of them. The new API key's secret is blurred in
  its dialog, and the playground key field is a password field.

## Checks

- On-screen names: `python3 check_screen.py raw` takes every number, identifier (anything with a hyphen, dot, slash,
  @ or digit) and capitalised name or label from each scene's caption and narration, and looks for it in the text the
  recording sampled from the screen during that scene. For this cut it found every term, with two deliberate
  exceptions that the narration states as such: "mock adapters" (chapter 0, the film's one note on where figures come
  from) and "Keycloak" (chapter 2, said to be not part of this build). Every remaining word was also listed against the
  screen and read through by hand; that review changed three scenes: the inference user's menu (the film no longer adds a
  viewer binding that would widen it), the scale outcome (shown on the contract's project table, which reads the new
  quota), and the approval (narrated so that "approved, by admin" lands after the click).
- A frame from every card and every scene was extracted from the final file and looked at: nothing blank, cut off or
  showing an error; the masks and the blurred secret hold.
- The harness files contain no model identifiers and no real company names other than Rafay, whose screens chapter 9
  labels on purpose, and the inference clouds the connector supports (chapter 10).
- Chapter 9's outcome caption recaps the approved Growth plan while the Rafay screen is shown, so check_screen.py lists
  "Growth" for that one scene; the plan is on screen in the scenes before it.
- Chapter 10's customer, call and outcome scenes are on Harbour Bank's own project, whose AI gateway page does not print
  the organisation's name, so check_screen.py lists "Harbour Bank" for the customer and outcome scenes. Fireworks AI is
  the vendor the connector names; it is not masked. The film calls no provider: Check connection answers from the mock.

## Audio

- Voice: Piper (en_US lessac voice, high-quality model) through its Python API with `normalize_audio=False`, one gain
  per clip to a -6 dBFS peak (`tts.py`; set `PIPER_VOICE` to the model file). Clips are cached by a hash of their text.
- Per chapter (`mux_ch.py`): each clip is resampled with soxr to 48 kHz, high-passed at 70 Hz and placed at its scene's
  start. No clip is sped up: every scene waits for its clip to finish.
- Whole film (`assemble.py`): the chapter videos are joined by stream copy, then a peak limiter and a two-pass linear
  loudnorm to -16 LUFS. Measured: -16.0 LUFS integrated, loudness range 3.9 LU, true peak -4.1 dBFS.

## Not in the console, so not shown

- Keycloak and the extra admin sign-in check: this build has development sign-in only. The sign-in page's "Real
  sign-in is single sign-on" is shown, and the narration says Keycloak is not part of this build.
- An organisation settings page: there is none. Chapter 1 shows what the console has at organisation level: the
  contract, the terms of the order (services, tenancy, sovereignty, billing mode), and the regions with the
  organisation's sovereign setting.
- Contract credits: the contract view has committed GPUs and their allocation, not credits.
- Inviting people one by one, and a finance viewer to sign in as: roles are bound to groups, and there is no viewer
  user. The film shows the bindings and the role choices (project admin, developer, inference user, viewer) without
  adding one, so the inference user's view stays as seeded.
- Slurm QOS: the bare-metal chapter shows the Kueue queue and its cohort.
- Editing a project budget: settings show the monthly budget read-only, and the new-project form has no budget field.
- Watching harbour-sft train: the clock is fixed, so it stays at step 0. A seeded run already in training,
  fee-maths-grpo, is shown instead.
- Calling harbour-chat in the playground: it is still being created, so the playground calls a model from the
  serverless pool through the same gateway with the new key. The reply is the mock adapter's, and the narration says so.
- A second admin approving capacity: Harbour Bank has one organisation admin. The nearest real flow is shown: the
  developer adds demand to the capacity pipeline, and the organisation admin, a second person, approves it and then
  raises the risk-models quota from 20 to 28.
- KV-cache savings per endpoint: the gateway's prompt-caching page is shown (hit rate, cached tokens, what caching
  saved).
- One console quirk seen while recording: after the quota is saved, the summary at the top of the project's settings
  still reads 20 GPUs until the next sign-in; the contract's project table and the quota editor read 28. The film shows
  the outcome on the contract's table.

## Re-recording a chapter

Run these in `docs/video/all-capabilities/` with the build served (set `CONSOLE_URL`):

1. Edit `ch/<chapter>.cjs`, the card in `chapters.json` or the chapter's lines in `scenes.py`, then run `python3 scenes.py`.
2. Run `PIPER_VOICE=<model> <piper venv>/bin/python tts.py <chapter>`.
3. Run `FAST=1 node rec.cjs <chapter> --test`, check the log for `ERR` and `missing` and the screenshots in
   `test/<chapter>/`, then run `node rec.cjs <chapter>` and `python3 check_screen.py raw <chapter>`.
4. Run `python3 mux_ch.py <chapter>`.
5. Run `python3 assemble.py ../all-capabilities.mp4 goal org roles bm project train serve scale cost sell end`.
6. Update the timestamps here from the `.chapters.json` it writes (not committed), and check frames again.

Recorded chapters, voice clips and test output are build output and are not in the repository.

## Script

| At | Caption | Narration |
|---|---|---|
| 0:00 | (chapter card) | Chapter 0: The goal. Objective: We want to run our AI workloads on rented GPUs, through bare metal, a platform or inference as a service, with costs and access under control. Outcome: We know the three offers, and where each one lives in the console. |
| 0:18 | Harbour Bank on AI Cloud | This is the AI Cloud console, signed in as admin@harbourbank.test. The heading shows Harbour Bank on usage billing, with 12 of 72 GPUs unallocated, and the projects below. |
| 0:30 | Services, chosen per project | Each project picks its services from the 13 in the plan: infrastructure, AI workloads, LLMOps, inference, and operate. |
| 0:39 | Bare metal, platform, inference as a service | The three offers meet when a model is deployed. Serverless is inference as a service, priced per token. Dedicated and shared fleet are the platform, priced per GPU-hour. Self-managed on bare metal is whole servers, per node-hour. As the sidebar says, the data is simulated in the browser: every figure in this film comes from mock adapters. |
| 1:02 | Outcome: three offers, one console | Outcome: every tier on one page, and you can move up a tier later. |
| 1:08 | (chapter card) | Chapter 1: Organisation. Objective: We want a signed contract for our GPU capacity, and our organisation set up around it. Outcome: The contract is signed and verified: 72 GPUs committed, 60 allocated, 12 free for new projects. |
| 1:26 | The contract and its GPUs | The contract is on the Contract and capacity tab, awaiting sign-off, for order ORD-2026-0117. It commits 72 GPUs: 24 H100 and 32 H200. 60 are allocated to 4 projects, 12 are unallocated, and 34.5 are in use. |
| 1:47 | Sign it, then verify it | The organisation admin accepts the contract and confirms. It now reads: signed by admin@harbourbank.test, on 9 Dec 2026. Verify signature: signature valid, key current. |
| 2:01 | Terms of the order | The terms of the order set the organisation up: the services ordered, shared and connected tenancy, not sovereign, and usage billing. |
| 2:10 | Regions and sovereignty | Regions and sovereignty lists where the bank can run: Sydney, the default; Melbourne; and Seoul, partner capacity, in preview. The organisation's sovereign setting is not set. |
| 2:22 | Outcome: contract signed, 12 GPUs unallocated | Outcome: the contract is signed and verified, with 12 GPUs unallocated for new projects. |
| 2:30 | (chapter card) | Chapter 2: Roles and responsibilities. Objective: We want everyone to sign in once and see only what their role needs. Outcome: Admins, developers and inference users each get their own view. |
| 2:44 | One sign-in page | Everyone signs in on one page. This build uses development sign-in, with one user per role: the organisation admin of Harbour Bank, a developer in the ML engineering group, and an inference user in the Applications group. |
| 2:58 | Real sign-in is single sign-on | The page says it: real sign-in is single sign-on. In production that is Keycloak. It is not part of this build, so it is not shown. |
| 3:07 | Roles are given to groups | Signed in as the admin, the support-assistant settings give roles to groups. ML engineering is developer, with all services enabled. Applications is inference user, limited to inference and serverless. A new binding is a group and a role: project admin, developer, inference user or viewer. |
| 3:26 | The admin sets the GPU quota | Only an admin sees the GPU quota editor. This project's quota is 8 GPUs. |
| 3:33 | A developer builds, but cannot change quota | Signed in as the developer, the same page has no quota editor and no members form: organisation admins and project admins manage members. The menu keeps data, fine-tune, evaluate, and compute: bare metal, clusters and workloads. |
| 3:49 | An inference user calls models | Signed in as the inference user, the menu shrinks: model registry, model library, deployments, AI gateway and playground, and the operate pages. |
| 3:59 | Outcome: each role sees only what it needs | Outcome: a menu shaped by each role. |
| 4:03 | (chapter card) | Chapter 3: Bare metal. Objective: We want whole GPU servers for training, and capacity we can count on. Outcome: An 8-GPU node is accepted, 8 H100 GPUs are reserved from January, and jobs run through a shared queue. |
| 4:20 | Order whole GPU servers | For training, the bank rents whole servers in the my-lab project. Order bare-metal servers offers 8-GPU nodes: H200, H100 or B200. We name it harbour-train, pick H100, a hardened image from the scanned list, and a reserved term of 3 months. |
| 4:38 | Accepted before billing starts | The node arrives with its host, h100-01. Before billing starts it passes acceptance. The acceptance report is signed, and Verify signature shows it valid, with the key current. |
| 4:51 | Allocated and accepted | Allocations lists harbour-train: 1 node, 8 GPUs, reserved for 3 months, allocated and accepted. |
| 4:59 | Quotas and holdings | Quotas and reservations shows a GPU quota of 72 across all projects, 40.5 GPUs held, and the holdings by region and GPU type. |
| 5:09 | Reserve GPUs for a window | To be sure of capacity next year, the bank reserves 8 H100 GPUs for 3 months, starting 1 Jan 2027. The reservation is listed as active, from 1 Jan to 1 Apr. |
| 5:22 | The capacity ledger | Back on the contract: 72 committed, 60 allocated, and 42.5 in use, which now counts my-lab's node. In use by project splits clusters, workloads and direct holdings. |
| 5:36 | A job on the shared queue | Not every job needs a whole server. In platform-lab, the PyTorch DDP template asks the queue for 2 GPUs. Run, and ddp-run is running. |
| 5:47 | Kueue queue and cohort | The queue admits it: a GPU quota of 24 H200, 2 GPUs of 24 admitted, and priority classes low, normal and high. The Kueue manifests put the cluster queue in the cohort gpu-pool. |
| 6:01 | Outcome: 8 × H100 reserved from 1 Jan | Outcome: the reservation is active, 8 H100 GPUs from 1 Jan, next to what the bank holds today. |
| 6:10 | (chapter card) | Chapter 4: Projects. Objective: We want a project for each team, with a quota, and a clear view of how busy our GPUs are. Outcome: A new project has an 8-GPU quota, and utilisation, memory, power and usage are measured. |
| 6:27 | A project in one step | A new project, harbour-llm, with a GPU quota of 8 and all 13 services in the plan. Create, and it opens on its home page. |
| 6:37 | Quota and budget | Its settings show the GPU quota, 8 GPUs, and the monthly budget: none. |
| 6:43 | How busy the GPUs are | A new project has no history, so for metrics we open risk-models. Busy means DCGM SM active. 16.5 GPUs are allocated, utilisation is 51.8%, 1,007 of 1,944 GPU-hours were busy, and idle cost $3,199 of $6,498. |
| 7:07 | One server in detail | One resource, risk-train, 8 H200: utilisation 78%, memory used 60.7%, 584 W a GPU on average, and 1 Xid error, with a health check. |
| 7:21 | Memory and power per GPU | GPUs now lists every GPU: SM active, memory used of 141 GB, power and temperature. |
| 7:30 | Usage from metering | Usage and billing names its sources: metering for usage, the billing platform for amounts. Over 7 days: USD 6,498.00, 792 GPU-hours, and 144 bare-metal node-hours. |
| 7:47 | Outcome: harbour-llm, with an 8-GPU quota | Outcome: harbour-llm is listed with its quota of 8, and the metrics are one click away. |
| 7:55 | (chapter card) | Chapter 5: Training. Objective: We want to fine-tune a model on our own data, and keep only results that pass our checks. Outcome: A fine-tune is launched, and the best checkpoint is registered for a second approver. |
| 8:09 | Choose the method | In support-assistant, a new fine-tune: supervised fine-tuning, a base model from the catalogue, and LoRA, small adapter weights. QLoRA and full parameter are the other choices. The training dataset is support-chats, 200 rows. |
| 8:25 | Know the cost before launch | The estimate: USD 0.59, on 1 H200, 20 GB needed, 36 steps over 180 training rows. We name the output harbour-sft and launch: status training, 0 of 36 steps. |
| 8:41 | A TrainJob through the queue | It runs as a TrainJob. The manifest carries the Kueue queue name and priority, and starts suspended until the queue admits it. |
| 8:50 | A run in training | Here is a run already in training, fee-maths-grpo: 44%, 1,000 of 2,280 steps, USD 2.49 so far against an estimate of USD 5.52. Its curves show mean reward. |
| 9:06 | Measures that matter | A finished run, support-70b-qlora: 890.6 tokens a second, model FLOPs utilisation of 25.4%, and goodput of 10%. DCGM shows 85% SM active and 119.2 of 141 GB used. |
| 9:25 | Register the best checkpoint | For support-tone-dpo, the checkpoint with the lowest held-out loss is registered. Evaluation: held-out loss 0.4476, the benchmark gate passed, and a judge win rate of 67% over 200 prompts. |
| 9:41 | A second admin approves | In the model registry the new version is a candidate. You registered this version: another project admin approves it. |
| 9:49 | Outcome: model registered, awaiting approval | Outcome: support-tone-dpo has a registered candidate, waiting for another project admin. |
| 9:57 | (chapter card) | Chapter 6: Inference. Objective: We want our model behind an endpoint, sized and priced for our traffic, and called with a key. Outcome: Two dedicated endpoints are created, and an inference key works in the playground. |
| 10:12 | From the registry to an endpoint | A new deployment from our own model, support-assistant-lora, on the Dedicated tier: reserved GPUs, single tenant, per GPU-hour. |
| 10:22 | Sized and priced | With N-gram speculative decoding on, the plan is 1 H200, tensor parallel 1, 1 replica at about 3,250 tokens a second, for USD 2,555.00 a month. |
| 10:36 | Create the endpoint | The review shows the vLLM chart. We name it harbour-chat and create the deployment: harbour-chat is being created. |
| 10:45 | The Optimiser recommends | For a code workload, the Optimiser recommends vLLM, 1 B200, and FP8 precision, each with its reason. |
| 10:53 | Speculative decoding and cost | Speculative decoding: ngram, 3 tokens per step, with no draft model. Cost: USD 0.49 per 1M output tokens, USD 3,650.00 a month, at USD 5.00 per GPU-hour from the billing platform. |
| 11:12 | Quantisation recipe | The quantisation recipe: FP8 W8A8, with the code to run it through the onboarding pipeline. |
| 11:20 | Apply it | We name it harbour-code and apply: harbour-code created on the dedicated tier, ready. |
| 11:26 | An inference key, shown once | In the AI gateway, create an API key, harbour-app. This is the only time the key is shown; the console keeps the last four characters only. |
| 11:36 | Try it in the playground | In the playground the key is used for this tab only. We pick a model, show token probabilities, and set reasoning effort to high. |
| 11:45 | A request through the gateway | A mock reply comes back through the gateway, with its reasoning and token probabilities. Prompts and replies are not stored. |
| 11:53 | Outcome: endpoints live, key working | Outcome: a key that works through the gateway, used for this tab only. |
| 11:59 | (chapter card) | Chapter 7: Scale. Objective: As traffic and training grow, we want more capacity without losing control. Outcome: Replicas scale up to 4, an approved demand lifts the quota from 20 to 28, and a second node is allocated. |
| 12:16 | Scale replicas with load | Traffic grows. On harbour-chat, autoscaling sets max replicas to 4: it holds 1 GPU when idle, up to 4 under load. |
| 12:25 | Route each task | In the gateway, a new route, harbour: summarise tasks go to harbour-chat, and everything else to the default chain, support-chat. Clients call route/harbour, and fallback is built in. |
| 12:37 | Savings from the prompt cache | Prompt caching: a hit rate of 95.4%, 11.6K of 12.1K prompt tokens cached, USD 0.0008 saved at 25% of the input price, and a first token in 46 ms. |
| 12:54 | A developer asks for GPUs | Training needs more GPUs. Signed in as the developer, in risk-models, the team adds demand to the pipeline: Harbour training nodes, 8 × H200 from Jan 2027, for 3 months. It is proposed. |
| 13:09 | The admin approves | Now a second person signs in: the organisation admin. The pipeline lists the demand from every project, with its stage. The admin approves it, and the stage reads approved, by admin. |
| 13:21 | Quota from 20 to 28 | The admin raises the risk-models quota from 20 to 28 GPUs, with 4 GPUs left unallocated. |
| 13:28 | One more node | And one more server: harbour-train-2, 1 H200 node, 8 GPUs, allocated and accepted. |
| 13:36 | Outcome: risk-models quota is 28 GPUs | Outcome: the contract's project table shows risk-models with a GPU quota of 28. |
| 13:43 | (chapter card) | Chapter 8: Cost and governance. Objective: We want to see what we used, what we are billed, and who holds which key. Outcome: Usage, invoices, prices and keys are on record, and prices are shown only to the roles that spend. |
| 13:59 | What was used | Usage for support-assistant over 7 days: USD 588.02, about USD 73.50 a day, 168 GPU-hours, and 14.2K tokens, 11.2K of them cached. It exports as CSV or FOCUS 1.4. |
| 14:19 | What was billed | Invoices and reconciliation: console total USD 7,086.02, invoice total USD 7,089.76, a difference of USD 3.74, within tolerance. The shadow invoice lists every SKU. |
| 14:38 | Prices, per product | The rate card prices every product. Page on to compute: node.H100.bare_metal at USD 19.00 per node-hour, node.H200.bare_metal at USD 26.00. |
| 14:52 | Who holds which key | API keys shows who created each key, when, and its use in the last 30 days. The contract keeps its signing keys: current, signed this. |
| 15:02 | Prices only for those who spend | Signed in as the inference user, usage is there but the rate card is not: it is shown to organisation admins and to members who can create resources. |
| 15:12 | Outcome: usage, bills, prices and keys on record | Outcome: the rate card is shown to organisation admins and to members who can create resources. |
| 15:20 | (chapter card) | Chapter 9: Commercial and Rafay. Objective: We want a plan that matches what we bought, and to know which screens come from Rafay. Outcome: Harbour Bank's Growth plan is approved by a second person, priority is outside the plan, and Rafay's screens are labelled. |
| 15:37 | The commercial team's view | On the operator console, Commercial lists every customer account. Harbour Bank is not set: all tiers are open. The sales lead signs in. |
| 15:47 | Propose a plan | The sales lead sets Harbour Bank on Growth, with the batch, background and standard tiers and 500 million tokens a month, and sends it for approval. |
| 15:57 | A second person approves | The change waits for approval, and its proposer cannot approve it. The commercial director approves it, and Harbour Bank shows its three tiers. |
| 16:05 | The customer sees its plan | On Service tiers, Harbour Bank sees its plan: Growth, with batch, background and standard. Priority is marked not in your plan. |
| 16:15 | Rafay screens are labelled | Clusters and Workloads carry the Rafay label in the menu, and the screen says what Rafay provides: managed Kubernetes. |
| 16:23 | Outcome: plan approved, Rafay screens labelled | Outcome: Harbour Bank's Growth plan is approved by a second person, priority is outside the plan, and Rafay's screens are labelled. |
| 16:33 | (chapter card) | Chapter 10: Inference clouds. Objective: We want to call models from other inference clouds, with our usual key, only once our provider approves it. Outcome: Fireworks AI is connected without a key in the console, Harbour Bank is approved by a second person, and it calls ext/fw/chat-large through the same gateway. |
| 16:55 | Connect an inference cloud | On Inference clouds, the partner lead connects Fireworks AI as fw, in the United States, with one model. No key is typed in: the connection names the secret PROVIDER_KEY_FIREWORKS, and the console shows it as not set. |
| 17:10 | Ask for a customer's access | Check connection answers connected; this demo calls no provider. The partner lead asks for Harbour Bank's access, which now waits for approval. |
| 17:19 | A second person approves | The partner lead cannot approve their own request. The commercial director approves it, and one customer is approved. |
| 17:27 | The customer sees the model | On AI gateway, Connect, Harbour Bank sees ext/fw/chat-large from Fireworks AI, marked leaves our GPUs, with a notice that requests pass through the provider. |
| 17:39 | Same key, same gateway | The code sample calls ext/fw/chat-large with the usual base URL and key. Tokens are metered on their own lines and priced in the billing platform. |
| 17:50 | Outcome: an external model, approved per customer | Outcome: Fireworks AI is connected without a key in the console, Harbour Bank is approved by a second person, and it calls ext/fw/chat-large through the same gateway. |
| 18:02 | (chapter card) | Chapter 11: Close. Three offers, one console. Contract signed and verified; 12 of 72 GPUs free. Each role sees only what it needs. Node accepted; 8 H100 reserved; jobs queued. A project with a quota, and its GPUs measured. Model fine-tuned and registered for approval. Endpoints sized, priced and called with a key. Up to 4 replicas, quota 20 to 28, a second node. Usage, bills, prices and keys on record. Growth plan approved by a second person; Rafay screens labelled. Fireworks AI connected; Harbour Bank approved; same key and gateway. |
