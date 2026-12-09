"""/v1/assistant: the platform assistant's read-only routes (docs/ASSISTANT.md).

- GET /workflows: the supported workflows and suggested prompts.
- POST /plan: intent -> workflow plan with step states, options at the open decision, insights and citations.
- POST /ask: a follow-up question about the page, the step or the options.

The caller needs read on the project; every tool behind the plan runs the existing route's permission check with the
caller's own user, inside a read-only session that is rolled back. The routes never call a mutating API, and the
person commits each step with the page's own button. The intent and the question are not stored or logged; the audit
record `assistant.plan` holds the workflow id and the step count only. Rate limits are the console's (auth.current_user).
"""
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...auth import current_user
from ...db import SessionLocal, get_db
from . import planner
from .adapters import get_assistant, timed_log
from .tools import ToolBox, readonly

router = APIRouter(prefix="/v1/assistant", tags=["assistant"])
WORKFLOW_PATTERN = "^(" + "|".join(w["id"] for w in planner.CAT["workflows"]) + ")$"


class ParamsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    months: int | None = Field(default=None, ge=1, le=12)
    gpus: int | None = Field(default=None, ge=1, le=512)
    gpu_type: str | None = Field(default=None, pattern="^(H100|H200|B200)$")
    prefer_cost: bool = False
    sovereign: bool = False
    scheduler: str | None = Field(default=None, pattern="^(slurm|kubernetes)$")


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    intent: str = Field(min_length=1, max_length=2000)
    page: str = Field(default="", max_length=300)
    parameters: ParamsIn | None = None
    # Set by the console to re-plan a workflow already chosen (after a commit, or from the catalogue); skips classification.
    workflow_id: str | None = Field(default=None, pattern=WORKFLOW_PATTERN)


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    question: str = Field(min_length=1, max_length=2000)
    page: str = Field(default="", max_length=300)
    workflow_id: str | None = Field(default=None, pattern=WORKFLOW_PATTERN)
    step_id: str | None = Field(default=None, max_length=40)
    parameters: ParamsIn | None = None


@router.get("/workflows")
def workflows(user=Depends(current_user)):
    """The workflows the assistant plans, with their steps and example prompts."""
    return {"version": planner.CAT["version"],
            "workflows": [{"id": w["id"], "title": w["title"], "description": w["description"], "examples": w["examples"],
                           "steps": [{"id": s, "title": planner.CAT["steps"][s]["title"], "page": planner.CAT["steps"][s]["page"]}
                                     for s, _ in w["steps"]]} for w in planner.CAT["workflows"]],
            "suggested_prompts": [w["examples"][0] for w in planner.CAT["workflows"]]}


def _audit(org_id: str, actor: str, project_id: str, workflow_id: str, steps: int) -> None:
    """In its own session: the request's session is read-only and rolled back."""
    with SessionLocal() as s:
        s.add(models.AuditLog(organisation_id=org_id, actor=actor, action="assistant.plan", target=project_id,
                              detail={"workflow_id": workflow_id, "step_count": steps}))
        s.commit()


@router.post("/plan")
def plan(body: PlanIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """A plan for the intent, grounded in the project's state. Changes nothing; the intent is not kept."""
    started = time.monotonic()
    project = perm.require(db, user, body.project_id, "read")
    email, org_id, pid = user.email, user.organisation_id, project.id
    with readonly(db):
        tb = ToolBox(db, user, project)
        out = get_assistant().plan(tb, body.intent, body.page, body.parameters.model_dump() if body.parameters else None,
                                   body.workflow_id)
        out = planner.finish(tb, out)
    _audit(org_id, email, pid, out["workflow_id"], len(out["steps"]))
    timed_log("assistant.plan", out["workflow_id"], [s["id"] for s in out["steps"]], out["planner"], started)
    return out


@router.post("/ask")
def ask(body: AskIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """An answer about the current page, step or options, with the options and their citations. Changes nothing."""
    started = time.monotonic()
    project = perm.require(db, user, body.project_id, "read")
    with readonly(db):
        tb = ToolBox(db, user, project)
        a = get_assistant().ask(tb, body.question, body.page, body.workflow_id, body.step_id,
                                body.parameters.model_dump() if body.parameters else None)
        a.pop("_plan", None)
        # Only the sources the answer uses, in the order it uses them.
        known = {c["id"]: c for c in tb.citations()}
        a["citations"] = [known[i] for i in a["citations"] if i in known]
    timed_log("assistant.ask", a["workflow_id"], [a["step_id"]] if a["step_id"] else [], a["planner"], started)
    return a
