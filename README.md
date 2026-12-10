# Inference AI Cloud console (prototype)

Independent prototype built from `SPEC.md`. Not a Sharon AI product.

## Try it end to end on your own computer

`docs/RUN-LOCALLY.md`: one script (`scripts\run-local.ps1` on Windows, `scripts/run-local.sh` on macOS and Linux)
starts the console with real local adapters. In the browser you can upload a chat file, a document or a zipped folder,
fine-tune a Qwen model with LoRA (on your GPU or CPU, with a live log), evaluate and approve it, deploy it, and chat
with it.

## Automate it from code

`docs/developer/` is the developer portal: getting started, authentication, the Python SDK (`sdk/python`), the
`aicloud` CLI (`cli/`), the OpenTofu/Terraform provider (`terraform-provider/`) and examples. The API reference is
`docs/api/openapi.json`, with the versioning and deprecation policy in `docs/api/README.md`.

## The full platform build

`docs/PROGRAMME-BUILD.md` maps every work package of the platform build programme to the code. The packages are:
bare metal as a service (`api/app/products/baremetal`), the platform (`.../platform`), inference (`.../inference`),
AI workloads (`.../workloads`), the console screens (`web/`), infrastructure as code (`deploy/`, `infra/`), the CI/CD
pipeline (`.github/workflows/`), performance tests (`perf/`) and the developer platform. `docs/PROGRAMME-STATUS.md`
says, per work package, what is built, how it is tested here and what waits for hardware or partner access.
**Demo video:** `docs/video/ai-cloud-reference-stack.mp4` (about 9 minutes, narrated; script, timings, set-up and what
is not shown in `docs/video/ai-cloud-reference-stack.md`) walks the platform for enterprise architects and buyers, layer
by layer in the order of the reference stack page, and says for each layer what is built and tested against mocks,
what is pinned in GitOps but not yet run on GPUs, and what is a gap: enterprise sign-in and security, the gateway and
policy layer (keys, routing, guardrails, latency and goodput with objectives), inference serving (the deployment
wizard with speculative decoding and a multi-node plan, the vllm-endpoint chart 0.3.0 with vLLM v0.35.0, a
deployment's time per output token), models and training (a fine-tune launch, a run's measures, compare runs,
checkpoints, the evaluation gate, a LoRA checkpoint loaded onto the deployment of its base), orchestration, compute and
bare metal, deployment profiles, usage and billing through the adapters, and what is still open. It was recorded on
the in-browser build with its simulated back ends.

**Assistant video:** `docs/video/assistant-journey.mp4` (about 6 minutes, narrated; script in
`docs/video/assistant-journey.md`, steps in `docs/TEST-SCENARIO.md` section D4) shows the platform assistant planning
risk data onboarding on risk-models: the plan, options with cost, risk and sources, a pre-filled form, the person's
commit, and the safety model.

**All capabilities video:** `docs/video/all-capabilities.mp4` (about 23 minutes, narrated; script, chapters with
timestamps, set-up, checks and what is not shown in `docs/video/all-capabilities.md`; harness in
`docs/video/all-capabilities/`) walks every capability of the console step by step, in the order an organisation works:
planning (the public Plan your organisation page, before anyone signs in); 1 contract sign-off and the allocated GPU
capacity (committed, reserved, allocated, unallocated, in use; accept, sign and verify); 2 projects, roles and quotas;
3 compute and bare metal; 4 the forecast (the pipeline against the contracted supply, with its recommendations); 5
training; 6 inference with vLLM and llm-d; 7 tokens and the gateway; 8 insights; 9 the platform assistant; and 10 the
close. It was recorded on the in-browser build with its simulated back ends.

Earlier versions: `docs/video/training-inference-cloud.mp4` (narrated, training, the inference platform and the
virtual cloud; script in `docs/video/training-inference-cloud.md`), `docs/video/journey-demo.mp4` (narrated, the
journeys through the redesigned console; script in `docs/video/journey-demo.md`, steps in `docs/TEST-SCENARIO.md`
section D3); recorded on the previous console, `docs/video/narrated-demo.mp4` (narrated, account to invoice; script in
`docs/video/narrated-demo.md`), `docs/video/platform-walkthrough.mp4` and `docs/video/full-app-walkthrough.mp4`
(console screens; section D2).

## What is here (phases 0 to 5a of the spec, and the web console)

- `api/`: FastAPI service with organisations, entitlements, projects, clusters, groups, role bindings and `GET /v1/me/access`.
- A mock orchestration adapter standing in for Rafay.
- Phase 1: models and model versions (`/v1/models`, `/v1/models/{id}/versions`, `/v1/model-versions/{id}`), a registry
  adapter (`REGISTRY_ADAPTER=mock` by default, or `mlflow` with `MLFLOW_TRACKING_URI`) and a seeded catalogue of open
  models that every project with the `models` service sees. Model routes take `?project_id=`.
- Phase 2: endpoints (`/v1/endpoints`, deploy, delete), API keys (`/v1/api-keys`) and the playground
  (`POST /v1/playground/chat`), with mock serving and gateway adapters (`SERVING_ADAPTER`, `GATEWAY_ADAPTER`; the
  Rafay, KServe and LiteLLM choices are stubs for now). The gateway holds API keys: the console keeps only the name and
  last four characters. Deploy uses the `replace` strategy; canary, promote and rollback come in phase 4.
- Phase 3: datasets (`/v1/datasets`: pre-signed upload, then `POST /v1/datasets/{id}/complete` validates the JSONL) and
  fine-tuning jobs (`/v1/training-jobs`, cancel, and `/logs` as server-sent events) with mock storage and training
  adapters (`STORAGE_ADAPTER`, `TRAINING_ADAPTER`). A reconciler (`app/workers/reconciler.py`, every
  `RECONCILE_INTERVAL` seconds) registers one `candidate` LoRA version per successful job, with the job and dataset as
  lineage. The mock trainer finishes after `MOCK_TRAINING_QUEUED_SECONDS` + `MOCK_TRAINING_RUNNING_SECONDS`.
- Phase 4: evaluations against a baseline (`/v1/evaluations`, mock `EVAL_ADAPTER`), the version stage machine
  (`/v1/model-versions/{id}/approve`, `/reject`, `/archive`), canary deploys (`strategy: canary`), `promote` and
  `rollback` on endpoints, and project lifecycle settings through `PATCH /v1/projects/{id}` (`require_eval_gate`,
  `auto_approve`, `default_eval_suite`, `max_regression`). With a default suite set, a finished training job starts its
  evaluation automatically.
- Phase 5: usage and billing (`GET /v1/usage`, `GET /v1/usage/export?format=csv|focus`). Usage is read from a
  `MeteringAdapter` (Rafay in production) and amounts from a `BillingAdapter`; the console counts nothing (SPEC.md 17.2).
  The export follows FOCUS 1.4. Organisations billed on contract see usage without amounts. The mock prices are
  invented placeholders.
- Phase 5a (SPEC.md 16.6):
  - The usage ledger: `usage_events`, one row per event from the metering adapter, upserted by `event_id`, so
    re-collecting never double-counts.
  - The billing platform's rate card is cached (`price_cache`), and so are its rated lines (`rated_usage`).
    `GET /v1/prices` serves the card.
  - `POST /v1/internal/usage/collect` (operator) collects; so does the reconciler, every `COLLECT_INTERVAL` seconds.
  - `GET /v1/usage` reads the ledger. Lines the billing platform has not rated yet show as `pending`.
  - Bare metal (`/v1/bare-metal`): whole 8-GPU nodes, counted against quota and billed as node-hours.
- Runtime connections (`app/adapters/runtimes.py`, `GET /v1/internal/runtimes`):
  - vLLM, llm-d, NVIDIA Dynamo, Triton and NIM: health, models, Prometheus metrics, and OpenAI chat with token usage,
    including cached tokens. Set them with `RUNTIME_URLS=vllm=http://host:8000,...`.
  - NeMo Helix (formerly NeMo microservices): health only.
  - `GATEWAY_ADAPTER=openai` sends playground chats to one of the chat runtimes.
  - The NeMo Agent Toolkit is not connected: NVIDIA ended its support on 7 December 2026, and serving is covered by
    Dynamo and Triton.
- Local adapters (`STORAGE_ADAPTER`, `TRAINING_ADAPTER`, `SERVING_ADAPTER` and `GATEWAY_ADAPTER` set to `local`):
  - files are stored on disk;
  - real LoRA training runs with `examples/qwen-finetune/train_lora.py`;
  - real answers come from transformers + PEFT;
  - document datasets (`format: documents`) are supported.

  These are for development, not production.
- Stage changes are mirrored to the model registry as the `console.stage` tag (`app/services/registry_sync.py`).
- Tests for tenant isolation, entitlement checks, quota, roles, the model registry, endpoints, keys, the playground,
  datasets, fine-tuning, evaluation, the stage machine and usage; plus live tests against a real MLflow server.
- `web/`: the Next.js console (home, models, datasets, fine-tuning jobs, evaluations, endpoints with promote and
  rollback, playground, API keys, usage and billing). The navigation follows `GET /v1/me/access`.
- `api/scripts/demo.py` loads a week of demo data; `docs/TEST-SCENARIO.md` is the step-by-step test with expected
  results; `docs/screenshots/` shows each screen.

## Run the tests (no Docker needed)

```
cd api
python -m venv .venv
.venv\Scripts\activate        (Windows)   or   source .venv/bin/activate
pip install -r requirements.txt
pytest
```

## Run the API locally

```
cd api
uvicorn app.main:app --reload
```

It uses a local SQLite file by default and seeds sample data on first start. Open http://127.0.0.1:8000/docs.
Sign in for development by sending the header `Authorization: Bearer dev:admin@harbourbank.test`.
Seeded users: `admin@harbourbank.test` (organisation admin), `dev@harbourbank.test` (developer), `app@harbourbank.test` (inference user), `admin@other.test` (another organisation).

## Run the web console

```
cd web
npm install
npm run dev
```

Open http://localhost:3000 and pick a seeded user. With the API running, `python scripts/demo.py` (in `api/`) loads
the demo data. See `docs/TEST-SCENARIO.md`.

## Run with Docker and PostgreSQL

```
docker compose up --build                      # Postgres, API on 8000, console on 3000
docker compose --profile mlflow up --build     # also an MLflow model registry on 5000
```

## Connect a model registry (MLflow)

Set `REGISTRY_ADAPTER=mlflow` and `MLFLOW_TRACKING_URI=http://<host>:5000` on the API. Check it with
`MLFLOW_LIVE_URI=http://<host>:5000 pytest tests/test_mlflow_live.py`. Details in `docs/TEST-SCENARIO.md` part C.

## Next step

Phases 5b and 5c of the spec (budgets and alerts, then invoices).
