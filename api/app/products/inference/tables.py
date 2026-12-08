"""Tables of the inference products (programme document section 7 and 14.3). Every row carries organisation_id and
project_id, and every query filters by both. No prompt, reply or file content is stored here: batch files live in the
customer's object storage (StorageAdapter) and only their metadata is kept."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class GatewayPolicy(Base):
    """A1.3: requested gateway policy for a project (api_key_id NULL) or one API key. The gateway enforces it; this row
    is the value the console asked for, pushed through the GatewayAdapter."""
    __tablename__ = "inference_gateway_policies"
    __table_args__ = (UniqueConstraint("project_id", "api_key_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    api_key_id: Mapped[str | None] = mapped_column(ForeignKey("api_keys.id"), nullable=True)
    requests_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)       # tokens per calendar month
    approved_models: Mapped[list | None] = mapped_column(JSON, nullable=True)
    updated_by: Mapped[str] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ModelProvenance(Base):
    """A1.6: licence and provenance of a project's own model. Catalogue models carry theirs in `catalogue.py`."""
    __tablename__ = "inference_model_provenance"
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    licence_id: Mapped[str] = mapped_column(String)
    source_repo: Mapped[str | None] = mapped_column(String, nullable=True)
    revision: Mapped[str | None] = mapped_column(String, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    model_card: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    recorded_by: Mapped[str] = mapped_column(String)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Reservation(Base):
    """A1.18: reserved throughput (guaranteed tokens per minute on a dedicated replica pool)."""
    __tablename__ = "inference_reservations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    model: Mapped[str] = mapped_column(String)
    tokens_per_minute: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="active")    # active | cancelled
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RoutingRule(Base):
    """A1.19: a virtual model `route/<name>` and its rules, per project."""
    __tablename__ = "inference_routing_rules"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    rules: Mapped[list] = mapped_column(JSON)          # [{"task", "max_price_per_mtok", "targets": [...]}]
    default: Mapped[list] = mapped_column(JSON)        # fall-back chain when no rule matches
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class LoraAdapter(Base):
    """A1.21: a LoRA adapter loaded on a shared base deployment (a dedicated endpoint)."""
    __tablename__ = "inference_lora_adapters"
    __table_args__ = (UniqueConstraint("endpoint_id", "name"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("endpoints.id"), index=True)
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    name: Mapped[str] = mapped_column(String)
    model_name: Mapped[str] = mapped_column(String)    # what clients send: "<endpoint model>:<name>"
    status: Mapped[str] = mapped_column(String, default="loaded")    # loaded | unloaded
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class InferenceFile(Base):
    """A1.9: metadata of a file uploaded for batch, or written by a batch job. The content is in object storage."""
    __tablename__ = "inference_files"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: "file-" + uuid.uuid4().hex[:24])
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    purpose: Mapped[str] = mapped_column(String)       # batch | batch_output
    filename: Mapped[str] = mapped_column(String)
    bytes: Mapped[int] = mapped_column(Integer)
    lines: Mapped[int] = mapped_column(Integer)
    uri: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class BatchJob(Base):
    """A1.9: a batch job; its state is mirrored from the batch system (BatchAdapter)."""
    __tablename__ = "inference_batches"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: "batch_" + uuid.uuid4().hex[:24])
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    api_key_id: Mapped[str] = mapped_column(String)    # the gateway's id of the key that submitted it, not the secret
    endpoint: Mapped[str] = mapped_column(String)
    input_file_id: Mapped[str] = mapped_column(String)
    output_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    error_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    completion_window: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="validating")
    request_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    batch_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    in_progress_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OnboardingRun(Base):
    """A1.22: one run of the model onboarding pipeline; each step's outcome is recorded in `steps`."""
    __tablename__ = "inference_onboarding_runs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id"))
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("endpoints.id"))
    quantisation: Mapped[str] = mapped_column(String)
    quality_tolerance: Mapped[float] = mapped_column(Float)
    canary_percent: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="running")    # running | succeeded | failed
    steps: Mapped[list] = mapped_column(JSON, default=list)
    candidate_version_id: Mapped[str | None] = mapped_column(String, nullable=True)   # the quantised version
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ServerlessSignup(Base):
    """A1.8: a project signed up for the serverless API."""
    __tablename__ = "inference_serverless_signups"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    accepted_terms: Mapped[bool] = mapped_column(Boolean, default=True)
    signed_up_by: Mapped[str] = mapped_column(String)
    signed_up_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
