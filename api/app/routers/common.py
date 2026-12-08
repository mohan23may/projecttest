"""Helpers shared by the routers."""
from sqlalchemy.orm import Session

from .. import models, permissions as perm

MAX_LIMIT = 100


def page(db: Session, query, limit: int, cursor: str | None, render) -> dict:
    """Offset cursor. The cursor is opaque to clients so it can become a keyset cursor later without an API change."""
    try:
        offset = int(cursor) if cursor else 0
    except ValueError:
        perm.deny("invalid_request", "Bad cursor", 422)
    if offset < 0:
        perm.deny("invalid_request", "Bad cursor", 422)
    rows = list(db.scalars(query.offset(offset).limit(limit + 1)))
    more = len(rows) > limit
    return {"items": [render(r) for r in rows[:limit]], "next_cursor": str(offset + limit) if more else None}


def audit(db: Session, user: models.User, action: str, target: str, detail: dict | None = None) -> None:
    db.add(models.AuditLog(organisation_id=user.organisation_id, actor=user.email, action=action, target=target, detail=detail))
