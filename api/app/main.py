from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from . import catalogue, config, seed
from .adapters.registry import get_registry
from .db import Base, SessionLocal, engine
from .routers import api_keys, datasets, endpoints, evaluations, internal, models, playground, projects, training_jobs
from .workers import reconciler


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed.seed_services(db)
        catalogue.seed_catalogue(db, get_registry())
        if config.SEED_ON_START and config.AUTH_MODE == "mock":
            seed.seed_sample(db)
    worker = reconciler.start(config.RECONCILE_INTERVAL) if config.RECONCILE_INTERVAL > 0 else None
    yield
    if worker:
        worker[1].set()


app = FastAPI(title="Sharon AI Cloud console API (prototype)", version="0.1.0", lifespan=lifespan)
app.include_router(projects.router)
app.include_router(internal.router)
app.include_router(models.router)
app.include_router(endpoints.router)
app.include_router(api_keys.router)
app.include_router(playground.router)
app.include_router(datasets.router)
app.include_router(training_jobs.router)
app.include_router(evaluations.router)
if config.STORAGE_ADAPTER == "mock" and config.AUTH_MODE == "mock":
    from .routers import dev_storage
    app.include_router(dev_storage.router)


@app.exception_handler(HTTPException)
async def http_error(_, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
