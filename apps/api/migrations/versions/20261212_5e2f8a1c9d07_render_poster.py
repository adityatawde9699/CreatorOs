"""render poster

Revision ID: 5e2f8a1c9d07
Revises: 7c1e5a9d2b40
Create Date: 2026-12-12 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5e2f8a1c9d07"
down_revision: str | Sequence[str] | None = "7c1e5a9d2b40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("clip_render", sa.Column("poster_key", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("clip_render", "poster_key")
