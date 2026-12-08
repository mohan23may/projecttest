"""Deployments across four tiers and the NVIDIA NIM catalogue (docs/REDESIGN.md sections 3 and 4).

| Route | What it does |
|---|---|
| `GET /v1/inference/nim-catalogue` | NVIDIA NIM microservices by task, with the tiers each can run on |
| `POST /v1/deployments/plan` | GPU type and count, tensor parallelism, replicas, monthly cost and the Kubernetes objects |
| `POST /v1/deployments` | creates it: serverless (shared pool), dedicated (vLLM or NIM endpoint), shared (llm-d pool), bare metal |
| `GET /v1/deployments`, `GET/DELETE /v1/deployments/{id}` | list, read, remove |
"""
from . import nim_catalogue, tables  # noqa: F401
from .routes import catalogue_router, router as deployments_router

routers = [catalogue_router, deployments_router]
RESOURCE_NAMES = [(tables.Deployment, "deployment")]


def reset() -> None:
    nim_catalogue.reset()
