"""Journey states, derived from existing tables only. Every query filters by the caller's organisation and project."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...auth import current_user
from ...db import get_db

router = APIRouter(prefix="/v1/projects", tags=["guide"])


def _count(db: Session, project: models.Project, table, *where) -> int:
    q = select(func.count()).select_from(table).where(table.organisation_id == project.organisation_id,
                                                      table.project_id == project.id, *where)
    return db.scalar(q) or 0


class Facts:
    """What the project has, counted once per request."""

    def __init__(self, db: Session, project: models.Project):
        P = project
        own = (models.Model.source != "catalogue")
        self.datasets_ready = _count(db, P, models.Dataset, models.Dataset.status == "ready")
        self.datasets = _count(db, P, models.Dataset)
        self.jobs = _count(db, P, models.TrainingJob)
        self.jobs_running = _count(db, P, models.TrainingJob, models.TrainingJob.status.in_(["queued", "running"]))
        self.jobs_done = _count(db, P, models.TrainingJob, models.TrainingJob.status == "succeeded")
        own_ids = select(models.Model.id).where(models.Model.organisation_id == P.organisation_id,
                                                models.Model.project_id == P.id, own)
        self.own_models = _count(db, P, models.Model, own)
        self.own_versions = _count(db, P, models.ModelVersion, models.ModelVersion.model_id.in_(own_ids))
        self.approved = _count(db, P, models.ModelVersion, models.ModelVersion.model_id.in_(own_ids),
                               models.ModelVersion.stage.in_(["approved", "canary", "live"]))
        self.live = _count(db, P, models.ModelVersion, models.ModelVersion.model_id.in_(own_ids),
                           models.ModelVersion.stage == "live")
        self.evaluations = _count(db, P, models.Evaluation, models.Evaluation.status == "succeeded")
        live_eps = (models.Endpoint.status != "deleted")
        self.endpoints = _count(db, P, models.Endpoint, live_eps)
        self.ready_endpoints = _count(db, P, models.Endpoint, models.Endpoint.status == "ready")
        own_version_ids = select(models.ModelVersion.id).where(models.ModelVersion.model_id.in_(own_ids))
        self.own_routes = _count(db, P, models.EndpointRoute, models.EndpointRoute.model_version_id.in_(own_version_ids))
        self.routes = _count(db, P, models.EndpointRoute)
        self.keys = _count(db, P, models.ApiKey, models.ApiKey.revoked_at.is_(None))
        self.bare_metal = _count(db, P, models.BareMetalAllocation, models.BareMetalAllocation.status == "allocated")
        own = self._own_clusters(db, P)
        self.clusters = sum(1 for c in own if c.status == "ready")
        self.clusters_any = len(own)
        self.usage_events = db.scalar(select(func.count()).select_from(models.UsageEvent).where(
            models.UsageEvent.organisation_id == P.organisation_id, models.UsageEvent.project_id == P.id)) or 0
        self.services = perm.project_service_keys(db, P.id)
        self.tiers = self._tiers(db, P)
        self.guardrails = self._guardrails(db, P)
        self.routing_rules = self._routing(db, P)
        self.instances = self._instances(db, P)

    @staticmethod
    def _own_clusters(db, P) -> list:
        """The project's own clusters: managed clusters created in it, and clusters attached to it and to no other
        project. A shared cluster the project only has a namespace on is the organisation's, not the project's."""
        from ..platform.models import PlatformCluster
        rows = db.scalars(select(models.Cluster).join(models.ProjectCluster, models.ProjectCluster.cluster_id == models.Cluster.id)
                          .where(models.ProjectCluster.project_id == P.id, models.Cluster.organisation_id == P.organisation_id,
                                 models.Cluster.status != "deleted"))
        out = []
        for c in rows:
            managed = db.scalar(select(PlatformCluster.project_id).where(PlatformCluster.cluster_id == c.id,
                                                                         PlatformCluster.organisation_id == P.organisation_id))
            others = db.scalar(select(func.count()).select_from(models.ProjectCluster).where(
                models.ProjectCluster.cluster_id == c.id, models.ProjectCluster.project_id != P.id)) or 0
            if managed == P.id or (managed is None and others == 0):
                out.append(c)
        return out

    @staticmethod
    def _tiers(db, P) -> dict[str, int]:
        try:
            from ..deploy.tables import Deployment
        except ImportError:                                   # the deployments package is optional
            return {}
        rows = db.execute(select(Deployment.tier, func.count()).where(
            Deployment.organisation_id == P.organisation_id, Deployment.project_id == P.id,
            Deployment.status != "deleted").group_by(Deployment.tier))
        return {t: n for t, n in rows}

    @staticmethod
    def _guardrails(db, P) -> bool:
        try:
            from ..gateway.tables import GuardrailConfig
        except ImportError:
            return False
        return db.scalar(select(func.count()).select_from(GuardrailConfig).where(
            GuardrailConfig.organisation_id == P.organisation_id, GuardrailConfig.project_id == P.id)) > 0

    @staticmethod
    def _routing(db, P) -> int:
        from ..inference.tables import RoutingRule
        return _count(db, P, RoutingRule)

    @staticmethod
    def _instances(db, P) -> int:
        try:
            from ..platform.models import GpuInstance
        except ImportError:
            return 0
        return _count(db, P, GpuInstance, GpuInstance.status == "running")


def _steps(raw: list[tuple]) -> list[dict]:
    """(key, title, done, reason_done, reason_todo, href, action, blocked_reason) -> steps. The first step not done is
    `current`; a step with a blocked reason that is not done is `blocked`."""
    out, current_seen = [], False
    for key, title, done, why_done, why_todo, href, action, blocked in raw:
        if done:
            state, reason = "done", why_done
        elif blocked:
            state, reason = "blocked", blocked
        elif not current_seen:
            state, reason, current_seen = "current", why_todo, True
        else:
            state, reason = "todo", why_todo
        out.append({"key": key, "title": title, "state": state, "reason": reason, "href": href, "action_label": action})
    return out


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def journeys(f: Facts) -> list[dict]:
    serving = "inference" in f.services or "serverless" in f.services
    no_serving = None if serving else "Inference is not enabled in this project. A project admin can enable it."
    no_models = None if "models" in f.services else "Models and fine-tuning are not enabled in this project."
    any_tier = sum(f.tiers.values())
    own_deployed = f.own_routes > 0 or any(f.tiers.get(t) for t in ("dedicated", "shared", "bare_metal"))
    protected = f.guardrails or f.routing_rules > 0
    trained = [
        ("bring", "Bring your model", f.own_versions > 0,
         f"{_plural(f.own_models, 'model')} in the registry with {_plural(f.own_versions, 'version')}.",
         "Register weights from object storage, a Hugging Face repo or a finished fine-tuning job.",
         "/registry?tab=onboarding", "Register a model", no_models),
        ("tier", "Choose how to serve it", own_deployed,
         "Deployed: " + (", ".join(f"{n} {t.replace('_', ' ')}" for t, n in f.tiers.items()) or f"{_plural(f.own_routes, 'route')} to your versions") + ".",
         "Pick serverless, a dedicated vLLM or NIM endpoint, a shared llm-d fleet or your own bare metal. The planner sizes the GPUs and prices it.",
         "/deployments?tab=new", "Plan a deployment", no_serving),
        ("protect", "Protect it at the gateway", protected,
         "Guardrails or routing rules are set for this project.",
         "Turn on input and output guardrails (jailbreak, content safety, PII masking) and add a route with a fallback.",
         "/gateway?tab=guardrails", "Set guardrails", no_serving),
        ("key", "Create an API key", f.keys > 0, f"{_plural(f.keys, 'active key')}.",
         "Create a key with per-key token limits for the application that will call the model.",
         "/gateway?tab=keys", "Create a key", no_serving),
        ("test", "Test it", f.usage_events > 0 and f.routes > 0, "Requests have reached the gateway.",
         "Send a few prompts in the playground, or compare it with the base model side by side.",
         "/playground", "Open the playground", no_serving),
        ("live", "Go live", f.live > 0, "A version of your model is live.",
         "Promote the canary to 100% of traffic once the evaluation and test look right.",
         "/deployments?tab=endpoints", "Promote", no_serving),
    ]
    ready_made = [
        ("pick", "Pick a model", any_tier > 0 or f.routes > 0,
         "A catalogue model is deployed or reachable.",
         "Browse NVIDIA NIM microservices and open models by task: chat, embedding, reranking, vision, safety.",
         "/model-catalogue", "Browse the catalogue", no_serving),
        ("tier", "Serverless or dedicated", any_tier > 0 or f.endpoints > 0,
         f"{_plural(f.endpoints, 'endpoint')} in this project.",
         "Serverless bills per token on a shared pool; dedicated reserves GPUs for you and bills per GPU-hour.",
         "/deployments?tab=new", "Choose a tier", no_serving),
        ("protect", "Gateway and key", f.keys > 0, f"{_plural(f.keys, 'active key')}.",
         "Create an API key and decide its rate and token limits; guardrails are optional.",
         "/gateway?tab=keys", "Create a key", no_serving),
        ("try", "Try it", f.usage_events > 0, "Requests have reached the gateway.",
         "Chat with the model in the playground.", "/playground", "Open the playground", no_serving),
        ("code", "Call it from your code", f.usage_events > 0, "Your application is calling the gateway.",
         "Copy the OpenAI- or Anthropic-format snippet with your key and the model name.",
         "/deployments?tab=serverless", "Get the code", no_serving),
    ]
    finetune = [
        ("data", "Upload your data", f.datasets_ready > 0, f"{_plural(f.datasets_ready, 'dataset')} validated.",
         "Upload chat examples as JSONL. The console checks the format and counts rows; the content is not stored here.",
         "/data", "Upload a dataset", no_models),
        ("base", "Pick a base model and train", f.jobs > 0,
         f"{_plural(f.jobs, 'job')}" + (f", {f.jobs_running} running" if f.jobs_running else "") + ".",
         "Choose a base model and GPUs; LoRA is the default and costs least.", "/fine-tune", "Start a job",
         no_models if no_models else (None if f.datasets_ready else "Upload a dataset first.")),
        ("evaluate", "Evaluate against the base", f.evaluations > 0, f"{_plural(f.evaluations, 'evaluation')} finished.",
         "Compare the new version with the base model on your test set before anyone uses it.",
         "/evaluate", "Run an evaluation", no_models if no_models else (None if f.jobs_done else "Wait for a training job to finish.")),
        ("approve", "Approve the version", f.approved > 0, f"{_plural(f.approved, 'version')} approved.",
         "Approve the version that passed so it can be deployed.", "/registry", "Review versions", no_models),
        ("deploy", "Deploy it", own_deployed, "Your fine-tuned model is serving.",
         "Continue with \"I have a trained model\" from step 2.", "/journey/trained-model", "Continue", no_serving),
    ]
    compute = [
        ("purpose", "Say what it is for", f.clusters_any > 0 or f.bare_metal > 0 or f.instances > 0,
         "The project has compute.", "Training, inference or both decides the shape: whole servers, a cluster or one GPU.",
         "/journey/gpus", "Choose", None),
        ("shape", "Choose the shape", f.clusters_any > 0 or f.bare_metal > 0 or f.instances > 0,
         ", ".join(x for x in [f.clusters_any and _plural(f.clusters_any, "cluster"), f.bare_metal and _plural(f.bare_metal, "bare-metal allocation"),
                               f.instances and _plural(f.instances, "GPU instance")] if x) + ".",
         "Bare-metal servers, a managed Kubernetes or Slurm cluster, or a single GPU instance.",
         "/clusters", "Create compute", None),
        ("region", "Region and sovereignty", f.clusters_any > 0 or f.bare_metal > 0, "Placed in a region.",
         "Pick the region that meets your data-residency rules.", "/capacity?tab=regions", "Check regions", None),
        ("term", "Reserve or on demand", f.bare_metal > 0 or f.clusters_any > 0, "Capacity is held for the project.",
         "Reserved terms cost less per hour; on demand can be released at any time.", "/capacity", "See quotas", None),
        ("access", "Get access", f.clusters > 0 or f.bare_metal > 0 or f.instances > 0, "Compute is ready to use.",
         "Download the kubeconfig, add an SSH key or open a workspace.", "/clusters", "Connect", None),
    ]
    scale = [
        ("current", "Start from a deployment", f.endpoints > 0, f"{_plural(f.endpoints, 'endpoint')} to scale.",
         "Deploy a model first.", "/deployments?tab=new", "Deploy", no_serving),
        ("tier", "Move up a tier", bool(f.tiers.get("shared") or f.tiers.get("bare_metal")),
         "Running on a shared llm-d fleet or your own bare metal.",
         "Move several models onto one llm-d pool with KV-cache-aware routing, or run them yourself on bare metal.",
         "/deployments?tab=new&tier=shared", "Plan the move", no_serving if no_serving else (None if f.endpoints else "Deploy a model first.")),
        ("autoscale", "Autoscaling and routing", f.routing_rules > 0, f"{_plural(f.routing_rules, 'routing rule')}.",
         "Route by task or price with a fallback chain, and set replica limits.", "/gateway?tab=routes", "Add a route", no_serving),
        ("cost", "Check the cost", f.usage_events > 0, "Usage is being reported.",
         "See GPU-hours and tokens by day and compare tiers.", "/usage", "Open usage", None),
    ]
    J = [("trained-model", "I have a trained model", "Serve a model you trained, safely, at the right size and price.", trained),
         ("ready-made", "Use a ready-made model", "Start with an NVIDIA NIM or open model, serverless or dedicated.", ready_made),
         ("fine-tune", "Fine-tune on my data", "Teach a base model your tone and answers, then evaluate it.", finetune),
         ("gpus", "I need GPUs", "Bare-metal servers, a managed cluster or a single GPU.", compute),
         ("scale", "Scale my inference", "From one endpoint to a multi-tenant llm-d fleet or your own bare metal.", scale)]
    out = []
    for key, title, desc, raw in J:
        steps = _steps(raw)
        done = sum(s["state"] == "done" for s in steps)
        out.append({"key": key, "title": title, "description": desc, "steps": steps, "done": done, "total": len(steps)})
    return out


@router.get("/{project_id}/journeys")
def get_journeys(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read")
    j = journeys(Facts(db, project))
    nxt = next(({"journey": x["key"], **s} for x in j if 0 < x["done"] < x["total"] for s in x["steps"] if s["state"] == "current"),
               None) or next(({"journey": x["key"], **s} for x in j for s in x["steps"] if s["state"] == "current"), None)
    return {"journeys": j, "next": nxt}
