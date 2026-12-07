import uuid
from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.orm import Session, SessionTransaction, sessionmaker

from creatoros.config import get_settings

_TENANT_KEY = "workspace_id"


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def _apply_tenant(connection: Connection, workspace_id: uuid.UUID | None) -> None:
    # Transaction-local: never leaks to the next user of a pooled connection.
    connection.execute(
        text("select set_config('app.workspace_id', :wid, true)"),
        {"wid": str(workspace_id) if workspace_id else ""},
    )


@event.listens_for(Session, "after_begin")
def _on_begin(session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    _apply_tenant(connection, session.info.get(_TENANT_KEY))


def set_tenant(session: Session, workspace_id: uuid.UUID) -> None:
    """Scope row-level security to one workspace for this session (every transaction it opens)."""
    session.info[_TENANT_KEY] = workspace_id
    if session.in_transaction():
        _apply_tenant(session.connection(), workspace_id)


def get_db() -> Iterator[Session]:
    with get_sessionmaker()() as session:
        yield session
