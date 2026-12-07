import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.auth.deps import Principal
from creatoros.db.base import Base


def get_owned[M: Base](db: Session, model: type[M], obj_id: uuid.UUID, principal: Principal) -> M:
    """Fetch a tenant row or 404.

    RLS already scopes the session to the workspace; the explicit filter is a second layer.
    """
    columns = model.__table__.c
    obj = db.execute(
        select(model).where(columns.id == obj_id, columns.workspace_id == principal.workspace_id)
    ).scalar_one_or_none()
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return obj
