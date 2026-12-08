"""DCIM tables (programme B.1). The facility belongs to the platform, not to a tenant: these rows carry no
`organisation_id` and are read only by operator routes. Tenant names shown in a rack elevation come from the
bare-metal host records (`bm_hosts.organisation_id`) at read time. Live readings are not stored."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DcimSite(Base):
    __tablename__ = "dcim_sites"
    id: Mapped[str] = mapped_column(String, primary_key=True)      # the DCIM system's id
    name: Mapped[str] = mapped_column(String)
    slug: Mapped[str] = mapped_column(String)
    region: Mapped[str] = mapped_column(String, index=True)        # catalogue region id
    status: Mapped[str] = mapped_column(String, default="active")


class DcimRack(Base):
    __tablename__ = "dcim_racks"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    site_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str] = mapped_column(String)
    room: Mapped[str] = mapped_column(String, default="")
    row: Mapped[str] = mapped_column(String, default="")
    u_height: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String)
    cooling: Mapped[str] = mapped_column(String)                   # air | rdhx | liquid
    cooling_kw: Mapped[float] = mapped_column(Float)


class DcimDevice(Base):
    __tablename__ = "dcim_devices"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    rack_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str] = mapped_column(String, index=True)
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    face: Mapped[str] = mapped_column(String, default="front")
    u_height: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String)                      # gpu-server | pool-node | switch | other
    serial: Mapped[str] = mapped_column(String, default="")
    gpu_type: Mapped[str] = mapped_column(String, default="")
    gpu_count: Mapped[int] = mapped_column(Integer, default=0)
    max_draw_w: Mapped[float] = mapped_column(Float, default=0)
    host_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)   # bm_hosts.id when it is a host


class DcimPowerFeed(Base):
    __tablename__ = "dcim_power_feeds"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    rack_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str] = mapped_column(String)
    panel: Mapped[str] = mapped_column(String)
    leg: Mapped[str] = mapped_column(String)                       # A | B
    voltage: Mapped[float] = mapped_column(Float)
    amperage: Mapped[float] = mapped_column(Float)
    phase: Mapped[str] = mapped_column(String)
    max_utilization: Mapped[float] = mapped_column(Float)


class DcimSyncRun(Base):
    """One pull from the DCIM system and what it changed."""
    __tablename__ = "dcim_sync_runs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    adapter: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    summary: Mapped[dict] = mapped_column(JSON)                    # kind -> {added, removed, changed, total}
    changes: Mapped[list] = mapped_column(JSON)                    # [{kind, id, name, change, fields}] (first 500)
    unplaced_hosts: Mapped[list] = mapped_column(JSON, default=list)
