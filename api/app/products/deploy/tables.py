from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base
from ...models import _id


class Deployment(Base):
    """A model served on one of the four tiers (docs/REDESIGN.md section 3). Dedicated and shared deployments own an
    endpoint row; serverless ones use the platform's pool; bare-metal ones point at the project's servers and carry
    the manifests the customer applies."""
    __tablename__ = "deployments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    tier: Mapped[str] = mapped_column(String)                 # serverless | dedicated | shared | bare_metal
    source: Mapped[dict] = mapped_column(JSON)                # {kind, id, name, task, ...}: catalogue facts, never weights
    plan: Mapped[dict] = mapped_column(JSON)                  # the sizing the deployment was created with
    endpoint_id: Mapped[str | None] = mapped_column(String, nullable=True)
    allocation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="provisioning")  # provisioning | ready | manifests_ready | deleted
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
