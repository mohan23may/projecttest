"""Guided journeys for the console (docs/REDESIGN.md section 2).

`GET /v1/projects/{project_id}/journeys` returns five journeys, each a list of steps with a state worked out from what
the project already has (models, datasets, jobs, endpoints, keys, clusters, bare metal, deployments, guardrails).
Nothing is stored: a step done anywhere in the console, the CLI or the API is ticked here.
"""
from .routes import router  # noqa: F401
