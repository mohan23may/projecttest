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
