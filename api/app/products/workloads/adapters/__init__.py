"""Adapters for AI workloads. Each has a mock default chosen by an environment variable in app/config.py."""
from . import jupyterhub, kube, retrieval, slurm, tracking


def reset() -> None:
    for m in (jupyterhub, kube, retrieval, slurm, tracking):
        m.reset()
