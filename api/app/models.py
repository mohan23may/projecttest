"""Tables for SPEC.md section 15.5 (organisations, projects, services and access)."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Organisation(Base):
    __tablename__ = "organisations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    name: Mapped[str] = mapped_column(String, unique=True)
    rafay_org_id: Mapped[str | None] = mapped_column(String, nullable=True)
    gpu_quota_total: Mapped[int] = mapped_column(Integer, default=0)
    billing_mode: Mapped[str] = mapped_column(String, default="usage")  # usage | contract


class Service(Base):
    __tablename__ = "services"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    layer: Mapped[str] = mapped_column(String)
    package: Mapped[str] = mapped_column(String)  # bare_metal | ai_platform | ai_workloads | ai_inference | included
    screens: Mapped[str] = mapped_column(String)  # rafay_white_label | sharon_built


class Entitlement(Base):
    __tablename__ = "entitlements"
    __table_args__ = (UniqueConstraint("organisation_id", "service_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"))
    service_key: Mapped[str] = mapped_column(ForeignKey("services.key"))
    status: Mapped[str] = mapped_column(String, default="active")


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"))
    email: Mapped[str] = mapped_column(String, unique=True)
    is_org_admin: Mapped[bool] = mapped_column(default=False)


class Group(Base):
    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("organisation_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)


class GroupMember(Base):
    __tablename__ = "group_members"
    group_id: Mapped[str] = mapped_column(ForeignKey("groups.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


class Cluster(Base):
    __tablename__ = "clusters"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)  # kubernetes | slurm
    gpu_type: Mapped[str] = mapped_column(String)
    gpu_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="provisioning")
    rafay_cluster_id: Mapped[str | None] = mapped_column(String, nullable=True)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("organisation_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"))
    name: Mapped[str] = mapped_column(String)
    environment: Mapped[str] = mapped_column(String, default="development")
    status: Mapped[str] = mapped_column(String, default="provisioning")
    gpu_quota: Mapped[int] = mapped_column(Integer, default=0)
    monthly_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rafay_project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ProjectService(Base):
    __tablename__ = "project_services"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    service_key: Mapped[str] = mapped_column(ForeignKey("services.key"), primary_key=True)


class ProjectCluster(Base):
    __tablename__ = "project_clusters"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    cluster_id: Mapped[str] = mapped_column(ForeignKey("clusters.id"), primary_key=True)
    namespace: Mapped[str] = mapped_column(String)


class RoleBinding(Base):
    __tablename__ = "role_bindings"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    principal_type: Mapped[str] = mapped_column(String)  # group | user | service_account
    principal_id: Mapped[str] = mapped_column(String)
    role: Mapped[str] = mapped_column(String)  # project_admin | developer | inference_user | viewer
    services: Mapped[list | None] = mapped_column(JSON, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(String)
    actor: Mapped[str] = mapped_column(String)
    action: Mapped[str] = mapped_column(String)
    target: Mapped[str] = mapped_column(String)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OperatorAuditLog(Base):
    """Operator (platform staff) actions on /v1/internal routes: who, which route, when (docs/SECURITY.md). Operator
    routes act across tenants, so rows are not tenant data; `organisation_id` is set when the route names one. No
    request bodies, keys or tokens are stored."""
    __tablename__ = "operator_audit_log"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor: Mapped[str] = mapped_column(String)          # operator-realm subject / username, or "dev-operator" in mock
    method: Mapped[str] = mapped_column(String)
    route: Mapped[str] = mapped_column(String)          # the route template, e.g. /v1/internal/organisations/{org_id}
    path: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# Phase 1: model registry (SPEC.md sections 5 and 8). Catalogue models are shared by every organisation, so their
# organisation_id and project_id are NULL; every other model belongs to one organisation and one project.

class Model(Base):
    __tablename__ = "models"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String)
    source: Mapped[str] = mapped_column(String)  # catalogue | fine_tuned | uploaded
    base_model: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    license: Mapped[str | None] = mapped_column(String, nullable=True)
    mlflow_name: Mapped[str] = mapped_column(String, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("model_id", "version"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)               # console number, 1, 2, 3 per model
    registry_version: Mapped[int] = mapped_column(Integer)      # number the registry (MLflow) assigned
    artifact_uri: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String, default="full")  # full | lora
    stage: Mapped[str] = mapped_column(String, default="candidate")  # candidate | approved | canary | live | archived | rejected
    dataset_id: Mapped[str | None] = mapped_column(String, nullable=True)  # lineage, set from phase 3
    job_id: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)  # lineage; one version per job
    eval_id: Mapped[str | None] = mapped_column(String, nullable=True)     # lineage, set from phase 4
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


# Phase 2: endpoints, routes and API keys (SPEC.md sections 5, 8, 16.3 and 17.2).

class Endpoint(Base):
    __tablename__ = "endpoints"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)                # unique among the project's endpoints that are not deleted
    type: Mapped[str] = mapped_column(String)                # serverless | dedicated | batch
    gpu_type: Mapped[str | None] = mapped_column(String, nullable=True)
    gpus_per_replica: Mapped[int] = mapped_column(Integer, default=1)
    min_replicas: Mapped[int] = mapped_column(Integer, default=1)
    max_replicas: Mapped[int] = mapped_column(Integer, default=1)
    engine: Mapped[str] = mapped_column(String, default="vllm")      # vllm | nim
    routing: Mapped[str] = mapped_column(String, default="direct")   # direct | dynamo
    status: Mapped[str] = mapped_column(String, default="provisioning")  # provisioning | ready | failed | deleted
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    model_name: Mapped[str] = mapped_column(String)          # the `model` customers send to the gateway
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EndpointRoute(Base):
    __tablename__ = "endpoint_routes"
    __table_args__ = (UniqueConstraint("endpoint_id", "model_version_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("endpoints.id"), index=True)
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"), index=True)
    traffic_percent: Mapped[int] = mapped_column(Integer)


class ApiKey(Base):
    """No secret and no hash: the gateway holds the key (SPEC.md 17.2)."""
    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    last_four: Mapped[str] = mapped_column(String)
    scopes: Mapped[list] = mapped_column(JSON)
    external_id: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# Phase 3: datasets and fine-tuning (SPEC.md sections 5 and 8).

class Dataset(Base):
    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    uri: Mapped[str] = mapped_column(String)
    format: Mapped[str] = mapped_column(String, default="jsonl")
    rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String, default="awaiting_upload")  # awaiting_upload | ready | invalid
    validation: Mapped[dict | None] = mapped_column(JSON, nullable=True)     # counts and line numbers only, never content
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)
    # The owner's classification of the data: public | internal | confidential | restricted. It does not change how the
    # data is stored; the assistant (docs/ASSISTANT.md) reads it when it suggests where data and compute should live.
    classification: Mapped[str] = mapped_column(String, default="internal", server_default="internal")


class TrainingJob(Base):
    __tablename__ = "training_jobs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"), index=True)          # the fine-tuned model it adds a version to
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    base_model: Mapped[str] = mapped_column(String)
    base_model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    method: Mapped[str] = mapped_column(String, default="lora")
    hyperparams: Mapped[dict] = mapped_column(JSON)
    gpu_type: Mapped[str] = mapped_column(String)
    gpu_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="queued")  # queued | running | succeeded | failed | cancelled
    message: Mapped[str | None] = mapped_column(String, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    output_uri: Mapped[str] = mapped_column(String)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    gpu_seconds: Mapped[int] = mapped_column(Integer, default=0)
    model_version_id: Mapped[str | None] = mapped_column(ForeignKey("model_versions.id"), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


# Phase 4: evaluations, project lifecycle settings and canary rollouts (SPEC.md sections 5 and 8).
# New tables only, so an existing database keeps working without a migration.

class ProjectSettings(Base):
    __tablename__ = "project_settings"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    require_eval_gate: Mapped[bool] = mapped_column(default=True)
    auto_approve: Mapped[bool] = mapped_column(default=False)
    default_eval_suite: Mapped[str | None] = mapped_column(String, nullable=True)
    max_regression: Mapped[float] = mapped_column(default=0.0)   # how far a score may fall below the baseline and still pass


class Evaluation(Base):
    __tablename__ = "evaluations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"), index=True)
    baseline_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    suite: Mapped[str] = mapped_column(String)
    tasks: Mapped[list] = mapped_column(JSON)
    max_regression: Mapped[float] = mapped_column(default=0.0)
    status: Mapped[str] = mapped_column(String, default="queued")   # queued | running | succeeded | failed
    message: Mapped[str | None] = mapped_column(String, nullable=True)
    results: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    gate_passed: Mapped[bool | None] = mapped_column(nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)


class EndpointCanary(Base):
    """The rollout in progress on an endpoint: which route is the canary and which is stable."""
    __tablename__ = "endpoint_canaries"
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("endpoints.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    canary_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    stable_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    started_by: Mapped[str] = mapped_column(String)


class BareMetalAllocation(Base):
    """Whole GPU servers ordered through the OrchestrationAdapter (SPEC.md 16.2, 17.2: the console orders and shows
    status; Rafay runs the lifecycle). Billed on allocation time as node-seconds, never on GPU metrics (16.4).

    Served from real host records (app/products/baremetal: `bm_hosts.allocation_id`). Billing starts at `accepted_at`,
    the time of the signed acceptance report (programme B.5, test E5); until then the allocation awaits acceptance."""
    __tablename__ = "bare_metal_allocations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    gpu_type: Mapped[str] = mapped_column(String)
    nodes: Mapped[int] = mapped_column(Integer)
    gpus_per_node: Mapped[int] = mapped_column(Integer, default=8)
    status: Mapped[str] = mapped_column(String, default="allocated")   # allocated | released
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_by: Mapped[str] = mapped_column(String)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    image_id: Mapped[str | None] = mapped_column(String, nullable=True)            # bm_images.id (B.4)
    term: Mapped[str] = mapped_column(String, default="on_demand")                 # on_demand | reserved | committed (B.8)
    term_months: Mapped[int] = mapped_column(Integer, default=0)                   # length of a reserved or committed term
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)   # billing start (B.5)
    provisioning: Mapped[str] = mapped_column(String, default="automated")         # automated | manual (legacy, B.10)


class UsageEvent(Base):
    """The Sharon AI usage ledger (SPEC.md 16.6; project document 2.1 and F.5). A copy of what the MeteringAdapter
    reports (Rafay Usage Metering and Token Factory), keyed by `event_id` so collecting the same event again changes
    nothing but its latest quantity. The console does not count usage itself (17.2)."""
    __tablename__ = "usage_events"
    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(String, index=True)
    service_key: Mapped[str] = mapped_column(String)
    resource_id: Mapped[str] = mapped_column(String)
    meter: Mapped[str] = mapped_column(String)          # node_seconds | gpu_seconds | input_tokens | ...
    quantity: Mapped[str] = mapped_column(String)       # decimal as text, exact
    unit: Mapped[str] = mapped_column(String)
    sku: Mapped[str] = mapped_column(String)
    ts_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ts_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String)         # compute | tokens (which metering call reported it)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PriceCache(Base):
    """Read-only copy of SKU prices from the billing platform (SPEC.md 16.6). `organisation_id` is set for a price
    that applies to one organisation only."""
    __tablename__ = "price_cache"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    sku: Mapped[str] = mapped_column(String, index=True)
    meter: Mapped[str] = mapped_column(String)
    pricing_unit: Mapped[str] = mapped_column(String)
    units_per_pricing_unit: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[str] = mapped_column(String)     # decimal as text
    currency: Mapped[str] = mapped_column(String)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RatedUsage(Base):
    """Read-only copy of rated lines from the billing platform (SPEC.md 16.6), one row per usage event."""
    __tablename__ = "rated_usage"
    event_id: Mapped[str] = mapped_column(String, primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    sku: Mapped[str] = mapped_column(String)
    pricing_quantity: Mapped[str] = mapped_column(String)
    pricing_unit: Mapped[str] = mapped_column(String)
    unit_price: Mapped[str] = mapped_column(String)
    contract_price: Mapped[bool] = mapped_column(default=False)
    amount: Mapped[str] = mapped_column(String)
    currency: Mapped[str] = mapped_column(String)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class UsageSyncState(Base):
    """When usage, prices and rated lines were last copied for an organisation, for the "data as of" times."""
    __tablename__ = "usage_sync_state"
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), primary_key=True)
    usage_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    usage_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    prices_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rated_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
