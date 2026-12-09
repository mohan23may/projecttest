from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import catalogue, config, products, security, seed
from .adapters.registry import get_registry
from .db import Base, SessionLocal, engine
from .routers import (api_keys, bare_metal, datasets, endpoints, evaluations, internal, models, playground, projects,
                      session, training_jobs, usage)
from .services import registry_sync  # noqa: F401  (registers the stage mirror)
from .workers import reconciler


@asynccontextmanager
async def lifespan(app: FastAPI):
    if config.DB_CREATE_ALL:
        Base.metadata.create_all(engine)       # development and tests only (AUTH_MODE=mock)
    else:
        from . import migrations
        migrations.require_head(engine)        # the schema comes from the Alembic pre-sync Job
    with SessionLocal() as db:
        seed.seed_services(db)
        catalogue.seed_catalogue(db, get_registry())
        if config.SEED_ON_START and config.AUTH_MODE == "mock":
            seed.seed_sample(db)
    worker = reconciler.start(config.RECONCILE_INTERVAL) if config.RECONCILE_INTERVAL > 0 else None
    yield
    if worker:
        worker[1].set()


_LOCAL = [n for n, a in (("STORAGE_ADAPTER", config.STORAGE_ADAPTER), ("TRAINING_ADAPTER", config.TRAINING_ADAPTER),
                          ("SERVING_ADAPTER", config.SERVING_ADAPTER), ("GATEWAY_ADAPTER", config.GATEWAY_ADAPTER)) if a == "local"]
if _LOCAL and config.AUTH_MODE != "mock":
    # The local adapters run code and read files on this machine: development only (docs/RUN-LOCALLY.md).
    raise RuntimeError(f"{', '.join(_LOCAL)}=local needs AUTH_MODE=mock; local adapters are for development only")

security.startup_guard(config)

app = FastAPI(title="Sharon AI Cloud console API (prototype)", version="0.1.0", lifespan=lifespan)
# CORS only for the configured console origin(s); the console behind oauth2-proxy is same-origin and needs none.
# Credentials (cookies) are never allowed cross-origin.
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=security.CORS_METHODS,
                   allow_headers=security.CORS_HEADERS, expose_headers=security.CORS_EXPOSE, allow_credentials=False,
                   max_age=600)
app.add_middleware(security.SecurityHeaders)   # added last, so it wraps every response, CORS preflights included
app.include_router(session.router)
app.include_router(projects.router)
app.include_router(internal.router)
app.include_router(models.router)
app.include_router(endpoints.router)
app.include_router(api_keys.router)
app.include_router(playground.router)
app.include_router(datasets.router)
app.include_router(training_jobs.router)
app.include_router(evaluations.router)
app.include_router(usage.router)
app.include_router(bare_metal.router)
products.register_all(app)   # product packages under app/products (SPEC.md 18)
if config.AUTH_MODE == "mock" and all(a in ("mock", "local") for a in (
        config.STORAGE_ADAPTER, config.SERVING_ADAPTER, config.GATEWAY_ADAPTER, config.TRAINING_ADAPTER,
        config.EVAL_ADAPTER, config.METERING_ADAPTER)):
    from .routers import dev
    app.include_router(dev.router)


@app.exception_handler(HTTPException)
async def http_error(_, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail}, headers=exc.headers)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
