"""video labels

Revision ID: 7c1e5a9d2b40
Revises: aadc9e5159ec
Create Date: 2026-12-12 01:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7c1e5a9d2b40"
down_revision: str | Sequence[str] | None = "aadc9e5159ec"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name, length in (
        ("topic", 60),
        ("topic_source", 8),
        ("format", 40),
        ("format_source", 8),
        ("labels_model", 120),
    ):
        op.add_column("channel_video", sa.Column(name, sa.String(length=length), nullable=True))
    op.add_column("channel", sa.Column("label_job_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_channel_label_job_id_processing_job"),
        "channel",
        "processing_job",
        ["label_job_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_channel_label_job_id_processing_job"), "channel", type_="foreignkey"
    )
    op.drop_column("channel", "label_job_id")
    for name in ("labels_model", "format_source", "format", "topic_source", "topic"):
        op.drop_column("channel_video", name)
