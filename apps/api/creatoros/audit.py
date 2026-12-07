import uuid
from typing import Any

from sqlalchemy.orm import Session

from creatoros.models import AuditLog


def record(
    db: Session,
    action: str,
    *,
    workspace_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    data: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    """Append an audit entry in the caller's transaction. Never pass secrets in `data`."""
    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            data=data or {},
            ip=ip,
        )
    )
