# Test scenario: phases 1 to 5a in the web console

This walks through the console with the demo data: models, fine-tuning, evaluation, a canary, keys, the playground
and usage and billing (phase 5). Every external system is a mock unless you switch the registry to MLflow (part C).
Screenshots of each step are in `docs/screenshots/`.

## A. Start it

Three terminals, from the repository root.

1. API (SQLite, mock adapters, fast mock jobs):

   ```bash
   cd api && source .venv/bin/activate && rm -f console.db
   AUTH_MODE=mock PUBLIC_API_URL=http://localhost:8000 MOCK_TRAINING_RUNNING_SECONDS=6 uvicorn app.main:app --port 8000
   ```

   On Windows: `.venv\Scripts\activate`, `del console.db`, and set the variables with `set NAME=value` first.

2. Web console:

   ```bash
   cd web && npm install && npm run dev
   ```

3. Demo data (about 10 seconds):

   ```bash
   cd api && python scripts/demo.py
   ```

   It prints the project id and an API key. To start again, stop the API, delete `api/console.db` and repeat.

With Docker instead: `docker compose up --build` starts Postgres, the API (port 8000) and the console (port 3000);
then run step 3. (The compose file is checked with `docker compose config` but was not run in the build environment.)

Open http://localhost:3000.

## B. Walk through

Development sign-in only: you pick a seeded user, no password (`AUTH_MODE=mock`).

| # | Do | Expect |
|---|----|--------|
| 1 | Sign in as `admin@harbourbank.test`, open **support-assistant** | Home shows the six lifecycle steps, 1 own model, 2 endpoints, 1 fine-tuning job and this month's amount. Nav shows four groups: Infrastructure, AI workloads, Inference and Operate. Only Monitoring says "Later phase". Services the organisation is not entitled to are greyed out (section D2 entitles them). |
| 2 | **Models** | 5 catalogue models (stage `approved`) and `support-assistant-lora` v1 in stage `canary`. Click it: lineage shows the training job and dataset. Catalogue versions have no Approve/Reject buttons. |
| 3 | **Datasets**, **Fine-tuning jobs** | One validated dataset; one succeeded LoRA job on H200, 5 days ago, with its log. |
| 4 | **Evaluations** | One finished evaluation of the LoRA version against the Llama 3.1 8B baseline, passed. |
| 5 | **Endpoints** | `faq` (serverless, Qwen 100%) and `support-chat` (dedicated H200, Llama 90% stable, LoRA 10% canary) with **Promote** and **Roll back**. |
| 6 | **Playground**, pick `support-chat`, send "How do I reset my password?" | A mock reply with input, cached and output token counts. The prompt and reply are not stored by the console. |
| 7 | **Usage and billing** | Tiles: total in USD (about USD 588 for 7 days, mostly the H200 endpoint at USD 3.50 per GPU-hour), serving GPU-hours ≈ 168, training GPU-hours "< 0.01" (the mock job runs 12 GPU-seconds), tokens split into in, cached and out. "Data as of" and "Billed on use" in the header. |
| 8 | Hover a column in **Spend by day**; click **Show table** | Tooltip with the day and amount; the chart turns into a table of the same numbers. Every day of the period has a column, even with no usage. |
| 9 | Change **Group by** to Service, Resource, Meter; **Period** to Last 30 days; **Scope** to All projects | The breakdown and lines regroup; totals do not change between groupings. All projects adds a Project column. |
| 10 | **Export CSV** and **Export FOCUS 1.4** | Two downloads. The FOCUS file has one row per SKU, project and day with `BilledCost`, `ChargePeriodStart`, `ConsumedQuantity`, `SkuId` and others. |
| 11 | Back on **Endpoints**, click **Promote** on `support-chat` | LoRA goes to 100%; Llama route removed; on **Models** the LoRA version is `live`. |
| 11b | (instead of 11) **Roll back** | LoRA route removed, Llama back to 100%; LoRA version back to `approved`. |
| 12 | **API keys**: create a key | The secret is shown once, then only the last four characters. Revoke removes it. |
| 13 | Sign out, sign in as `app@harbourbank.test` (inference user) | Only the Inference items, and Usage, are usable; admin-only items (Quotas and reservations, Invoices and reconciliation, Operator: bare metal) are hidden. Home has no model or job tiles. Opening `/p/<id>/models` directly shows "Your role in this project does not include this service", not data. |
| 14 | Sign in as `dev@harbourbank.test` (developer) | Build and Serve pages work; no Scope selector on Usage (organisation admins only). |
| 15 | Sign in as `admin@northwind.test`, open **research** | Usage shows **On contract** instead of an amount, GPU-hours by day (H100 endpoint, 3 days), Price and Amount columns show "–". No Harbour Bank data anywhere. |
| 16 | Sign in as `admin@other.test` | No Harbour Bank projects. Opening an Harbour Bank project URL gives "not found". |

Things you can check through the API docs at http://localhost:8000/docs (sign-in header
`Authorization: Bearer dev:admin@harbourbank.test`):

- `GET /v1/usage?project_id=...&group_by=sku` returns the same totals as the page.
- `GET /v1/usage/export?format=focus` returns the header `X-FOCUS-Version: 1.4`.
- Creating datasets, training jobs, evaluations and endpoints is done here (the console pages list them; the create
  forms are a later step).
- `PATCH /v1/projects/{id}` with `{"require_eval_gate": true}`, then deploy a version without a passed evaluation:
  refused with `eval_gate`.

## C. Connect a real model registry (MLflow)

The console works with MLflow's model registry through `REGISTRY_ADAPTER=mlflow`. Verified against MLflow 3.18.

1. Start MLflow, either `docker compose --profile mlflow up mlflow` (port 5000) or:

   ```bash
   pip install mlflow==3.18.0 && mlflow server --host 127.0.0.1 --port 5000
   ```

2. Start the API with the registry switched:

   ```bash
   cd api && rm -f console.db
   AUTH_MODE=mock REGISTRY_ADAPTER=mlflow MLFLOW_TRACKING_URI=http://127.0.0.1:5000 uvicorn app.main:app --port 8000
   ```

   The development-only routes (including the clock the demo uses) are mounted only when every adapter is a mock, so
   `scripts/demo.py` stops at step 2 with this setting. Create the data through the API docs or the automated test below.

3. Open http://127.0.0.1:5000 → Models. Expect the 5 catalogue models (`catalogue.<name>`), each version with the tag
   `console.stage = approved`. A fine-tuned version appears as `<project id>.<model name>`; approve, deploy, promote it
   in the console and the tag follows (`approved`, `canary`, `live`).

4. Automated check against the running server:

   ```bash
   cd api && MLFLOW_LIVE_URI=http://127.0.0.1:5000 pytest tests/test_mlflow_live.py
   ```

   Three tests: create and read back a registered model and version, write the stage tag, and run the console flow end
   to end with the tag ending `live`.

What the console keeps and what MLflow keeps (SPEC.md 17.2): the console owns the stage, project and permissions;
MLflow holds the registered model, version and artifact location, with the stage mirrored as a tag. The tag is written
after the console's change commits. If MLflow is unreachable at that moment, the console's change still stands, the
error is logged, and the tag is not retried until that version's stage changes again (a retry queue is not built yet).

## D. Phase 5a: ledger, rate card, bare metal

1. With the demo loaded (step 7 of `demo.py` collects), open *Usage and billing*. The subtitle shows "Data as of" the
   collection time. Below the usage lines is the *Rate card*, from the billing platform's cache.
2. Collect again (it is safe to repeat):
   `curl -X POST -H "X-Operator-Key: dev-operator-key" -H "Content-Type: application/json" -d "{}" localhost:8000/v1/internal/usage/collect`.
   The totals do not change, because events are keyed by `event_id`.
3. Lines the billing platform has not rated yet show `pending` and a yellow note. The total leaves them out.
4. Bare metal (`POST /v1/bare-metal?project_id=...` with `{"name": "n1", "gpu_type": "H200", "nodes": 1}`) needs the
   `bare_metal` entitlement. Each node takes 8 GPUs of quota, and appears in usage as node-hours once collected.

## D2. Platform, inference and AI-workload screens (console C.5)

Setup, once, against a fresh API (operator key `dev-operator-key`, sign-in `Bearer dev:admin@harbourbank.test`):

1. Entitle Harbour Bank for every service: `PUT /v1/internal/organisations/{org}/entitlements` with
   `{"services": ["bare_metal","k8s","slurm","gpu_instances","jobs","workspaces","models","inference","serverless","observability","security","retrieval","confidential_ai"]}`.
2. Create a project `platform-lab` on `shared-serve` with `gpu_quota` 24 and all those services; enable them on
   **support-assistant** too (`PUT /v1/projects/{id}/services`).
3. Read the fleet: `POST /v1/internal/bare-metal/reconcile` and `POST /v1/internal/platform/reconcile` (body `{}`).

Signed in as `admin@harbourbank.test`. Every page shows a spinner while loading, an empty message with no data and a red box
for an API error; buttons the API would refuse are hidden or disabled.

| # | Screen (project) | Do | Expect |
|---|------------------|----|--------|
| 1 | **Bare metal** (platform-lab) | Order `train-pool`, H100, 1 node, an image and a term; open it; **Acceptance report**, **Verify signature** | Allocation with its host, power and image; Reboot, Reimage and Release. "Signature valid (ed25519:…)". Network overlay (VNI, VLAN, IB partition). A released allocation shows a sanitisation report. |
| 2 | **Clusters** | Create `train-k8s` from a shape; when `ready`, pick 1.33 and **Upgrade** | Status `upgrading`, then `ready` on 1.33 with **Roll back** enabled. Scale, fail-over and delete are disabled while the cluster is busy. |
| 3 | **GPU instances** | Launch on-demand, preemptible (`inst-h100-1x-preemptible`) and fractional (`vm-h100-half`) | Three instances, each with its pricing badge; the fractional SKU is labelled. |
| 4 | **Quotas and reservations** (admin) | **Reserve** | Tiles for quota, used and reserved; the reservation appears in holdings. |
| 5 | **Regions and sovereignty** | **Make project sovereign**, **Record evidence now** | Regions with country and sovereign eligibility; the project shows "sovereign, control plane au-syd-1"; an evidence record `compliant`. |
| 6 | **Marketplace** | **Subscribe** to a blueprint | Entitlement and order listed. Non-admins see no Subscribe button. |
| 7 | **Confidential AI** | open | A "not available" card (the API answers 503 `not_available`), not an error. |
| 8 | **Catalogue and SKUs** | open, filter SKUs | Catalogue version and checksum, changelog, SKUs, cluster shapes, SLA documents. |
| 9 | **Invoices and reconciliation** (support-assistant, admin) | change the period | Shadow invoice, invoices and the latest reconciliation run with its checks as a table (`matched` / `mismatch`). |
| 10 | **Operator: bare metal** (admin) | Enter `dev-operator-key`, **Use key**, **Run lifecycle pass**; filter `allocated`, open a host, **Inject health event** | The host goes `failed`, a break-fix ticket opens and a replacement is allocated. The key is kept in the browser tab only. |
| 11 | **Serverless models** (support-assistant) | **Reserve** throughput; open the Anthropic tab of "Use the API" | Models with rate limits and prices, service tiers, the reservation; curl for `/v1/inference/chat/completions` and `/v1/inference/anthropic/v1/messages` with `$API_KEY`. |
| 12 | **Model catalogue** | open | Licence and provenance per model, for catalogue and own models. |
| 13 | **Batch** | Paste an API key (from **API keys**), **Use key**, **Upload and start batch**; after about a minute **Refresh**, **Output** | `completed`, 2 done of 2, the output lines. The key stays in memory only. |
| 14 | **Routing and limits** | Save a policy (rpm 120, tpm 50000, budget), **Save route** | Policy and route listed. |
| 15 | **LoRA adapters** | **Load adapter** onto `support-chat` | Adapter `loaded`; **Unload** removes it. |
| 16 | **Fine-tune and promote** | **Start**; **Refresh** until `ready_to_promote`; **Promote** | Steps train → evaluate → promote; a new endpoint `ft-…` serves it. |
| 17 | **Model onboarding** | Pick `support-ft v1` and the `ft-…` endpoint, **Run pipeline** | Six steps (licence, quantise, benchmark, quality gate, parser tests, canary) each `passed`; a failure stops the run and shows its message. |
| 18 | **Experiments** | **Create** `lr-sweep`, **Log run** twice | Runs table with parameters and metrics; registered versions with lineage and evaluation. |
| 19 | **Training templates** | **Run**, **Render manifest** | The job is queued then running; the rendered YAML; **Manifest** per job, **Cancel** while queued or running. |
| 20 | **Queues** | **Show Kueue manifests** | ClusterQueue, quota, admitted GPUs, priority classes, waiting jobs and the YAML. |
| 21 | **Slurm** | **Create** a Slurm cluster, **Submit (sbatch)** | The job runs and appears in accounting for the last 7 days; shared file system shown. |
| 22 | **Workspaces** | **Start workspace** `gpu-notebook`, profile `gpu-1` | Running workspace with Stop; idle-cull setting. |
| 23 | **Retrieval** | **Create** a collection, **Ingest** text, **Search** | The document listed with its chunks; search returns chunks ranked by score. |

Screenshots of each screen: `docs/screenshots/platform-*.png`.

## E. The full flow with real training (local mode)

Follow `docs/RUN-LOCALLY.md`. Expected, on a laptop CPU with Qwen 0.5B and `support-chats.jsonl`:

| Step | What you see |
|---|---|
| Upload | "48 training examples · 48 chat" |
| Train, 24 steps | The progress bar and the log follow each step; done in under a minute (after the first model download), final loss about 2 |
| Evaluate | The gate passes. The scores are simulated in local mode. |
| Approve, then deploy | The endpoint shows "support-bot v1 · 100% · stable" |
| Chat | A reply in the bank's support tone, "Qwen/Qwen2.5-0.5B-Instruct + your LoRA adapter on cpu", plus token counts |
| Restart the script | Datasets, jobs, endpoints and chat still work: their state is in `local-data` |

Screenshots of this run are in `docs/screenshots/local-*.png`.

## F. Automated tests

```bash
cd api && pytest
```

123 tests pass. Four are skipped:
- three MLflow live tests, unless `MLFLOW_LIVE_URI` is set;
- the real-model test in `tests/test_local.py`, unless `LOCAL_MODEL_TEST=1` is set and torch is installed.

Phase 5a tests are in `tests/test_ledger.py`. Runtime tests are in `tests/test_runtimes.py`, and local-mode tests in
`tests/test_local.py`. Phase 5 tests are in
`tests/test_usage.py`: usage only comes from the metering adapter, contract mode hides amounts, contract prices apply
to one organisation, tenant isolation, roles, and the FOCUS export.
