from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base
from ...models import _id


class GuardrailConfig(Base):
    """The switches for one project's rails. Never any text a customer sent."""
    __tablename__ = "gateway_guardrails"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    config: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    updated_by: Mapped[str] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class GatewaySlo(Base):
    """A service-level objective for the project's traffic (docs/MEASUREMENTS.md): time to first token and inter-token
    latency targets, for the whole project (`scope` project, `ref` empty), one service tier (`ref` the tier) or one
    API key (`ref` the key's id). Goodput is the share of requests that meet the objective in force for them."""
    __tablename__ = "gateway_slos"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id", "scope", "ref"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    scope: Mapped[str] = mapped_column(String)            # project | tier | key
    ref: Mapped[str] = mapped_column(String, default="")
    ttft_ms: Mapped[int] = mapped_column(Integer)
    itl_ms: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[str] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
