"""The activity log that admins see."""

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from blutbild_buddy.models import Activity

KEEP = 2000


def record(db: Session, action: str, actor: str | None = None, target: str | None = None) -> None:
    """Add one line. Pass names of accounts only, never the name of a person."""
    db.add(Activity(action=action, actor=actor, target=target))
    db.flush()
    newest = db.scalar(select(func.max(Activity.id))) or 0
    db.execute(delete(Activity).where(Activity.id <= newest - KEEP))
