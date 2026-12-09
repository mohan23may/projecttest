"""Tables for the capacity forecast (docs/FORECAST.md). Every row carries `organisation_id`."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DemandItem(Base):
    """A planned workload in a project's pipeline: what it needs (GPU type and count), when (start month, duration or
    ongoing, optionally repeating) and how likely it is (stage and likelihood). The forecast weighs it by likelihood."""
    __tablename__ = "capacity_demand"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)                  # training | fine_tuning | inference | batch
    gpu_type: Mapped[str] = mapped_column(String)
    gpu_count: Mapped[int] = mapped_column(Integer)
    start_month: Mapped[str] = mapped_column(String)           # YYYY-MM
    duration_months: Mapped[int | None] = mapped_column(Integer, nullable=True)   # None: ongoing
    every_months: Mapped[int | None] = mapped_column(Integer, nullable=True)      # repeats every N months (e.g. 3: quarterly)
    stage: Mapped[str] = mapped_column(String)                 # idea | proposed | approved | committed
    likelihood: Mapped[float] = mapped_column(Float)
    region: Mapped[str] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)      # the admin who approved or committed it
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
