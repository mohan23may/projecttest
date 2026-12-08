# Sharon AI Cloud console (prototype)

Independent prototype built from `SPEC.md`. Not a Sharon AI product.

## What is here (phases 0 to 4 of the spec)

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
- Tests for tenant isolation, entitlement checks, quota, roles, the model registry, endpoints, keys, the playground,
  datasets, fine-tuning, evaluation and the stage machine.
- `web/`: empty; the Next.js console is the next phase.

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

## Run with Docker and PostgreSQL

```
docker compose up --build
```

## Next step

Open this folder in Claude Code and ask: "Read CLAUDE.md and SPEC.md, then build phase 1."
