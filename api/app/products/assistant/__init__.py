"""Platform assistant (docs/ASSISTANT.md): plans a workflow from a person's intent, grounded in the project's real
state, offers options at each decision from platform data, and explains pages. It never changes anything: the person
commits each step with the page's own button.

- catalogue.json: the six workflows, their steps and pages (copied to web/artifact/api/data/assistant.json).
- tools.py: read-only tools over the existing routes and adapters, with citations.
- planner.py: step states, options, insights and follow-up answers (deterministic).
- adapters.py: AssistantAdapter, `mock` (default) and `gateway` (an LLM for classification and wording only).
- routes.py: /v1/assistant/workflows, /plan and /ask.
"""
from .routes import router  # noqa: F401


def reset() -> None:
    from . import adapters
    adapters.set_assistant(None)
