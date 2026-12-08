# Sharon AI Cloud console (prototype)

Independent prototype built from `SPEC.md`. Not a Sharon AI product.

## What is here (phases 0 to 5 of the spec, and the web console)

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
Sign in for development by sending the header `Authorization: Bearer dev:admin@acme.test`.
Seeded users: `admin@acme.test` (organisation admin), `dev@acme.test` (developer), `app@acme.test` (inference user), `admin@other.test` (another organisation).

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

Phases 5a, 5b and 5c of the spec (price cache and rated usage, budgets and alerts, then invoices).
