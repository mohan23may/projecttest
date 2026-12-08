"""Host lifecycle state machine (programme B.2).

    discovered -> firmware_baseline -> burn_in -> tenant_ready -> allocated -> sanitising -> tenant_ready

`failed` and `maintenance` can be entered from the working states. A host that held tenant data
(`needs_sanitisation`) reaches tenant_ready only from sanitising, and only with a passing sanitisation report made
after it entered sanitising (B.6). Every other move is refused.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Host, HostEvent, SanitisationReport

TRANSITIONS: dict[str, set[str]] = {
    "discovered": {"firmware_baseline", "failed", "maintenance"},
    "firmware_baseline": {"burn_in", "failed", "maintenance"},
    "burn_in": {"tenant_ready", "sanitising", "failed", "maintenance"},
    "tenant_ready": {"allocated", "failed", "maintenance"},
    "allocated": {"sanitising", "failed"},
    "sanitising": {"tenant_ready", "failed"},
    "failed": {"maintenance"},
    "maintenance": {"firmware_baseline"},
}
STATES = set(TRANSITIONS)


class IllegalTransition(Exception):
    pass


def _utc(t: datetime) -> datetime:
    from datetime import timezone
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def transition(db: Session, host: Host, to: str, reason: str, at: datetime) -> None:
    if to not in TRANSITIONS.get(host.state, set()):
        raise IllegalTransition(f"{host.state} -> {to} is not allowed")
    if to == "tenant_ready" and host.needs_sanitisation:
        if host.state != "sanitising":
            raise IllegalTransition("host held tenant data: it must pass sanitisation before tenant_ready")
        reports = db.scalars(select(SanitisationReport).where(SanitisationReport.host_id == host.id,
                                                              SanitisationReport.passed.is_(True)))
        if not any(_utc(r.created_at) >= _utc(host.state_changed_at) for r in reports):
            raise IllegalTransition("no passing sanitisation report since the host entered sanitising")
        host.needs_sanitisation = False
    seq = (db.scalar(select(func.max(HostEvent.seq)).where(HostEvent.host_id == host.id)) or 0) + 1
    db.add(HostEvent(host_id=host.id, from_state=host.state, to_state=to, reason=reason, at=at, seq=seq))
    db.flush()
    host.state, host.state_changed_at = to, at
