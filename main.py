from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from . import config, seed
from .db import Base, SessionLocal, engine
from .routers import internal, projects


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed.seed_services(db)
        if config.SEED_ON_START and config.AUTH_MODE == "mock":
            seed.seed_sample(db)
    yield


app = FastAPI(title="Sharon AI Cloud console API (prototype)", version="0.1.0", lifespan=lifespan)
app.include_router(projects.router)
app.include_router(internal.router)


@app.exception_handler(HTTPException)
async def http_error(_, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": detail})


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
