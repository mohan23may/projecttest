# Sharon AI Cloud console (prototype)

Independent prototype built from `SPEC.md`. Not a Sharon AI product.

## What is here (phases 0, 0a and 0b of the spec)

- `api/`: FastAPI service with organisations, entitlements, projects, clusters, groups, role bindings and `GET /v1/me/access`.
- A mock orchestration adapter standing in for Rafay.
- Tests for tenant isolation, entitlement checks, quota and roles.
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
