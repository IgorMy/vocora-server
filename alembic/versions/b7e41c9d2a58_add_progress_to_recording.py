"""add progress to recording

Revision ID: b7e41c9d2a58
Revises: cc7297217cf7
Create Date: 2026-12-13 19:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e41c9d2a58"
down_revision: str | Sequence[str] | None = "cc7297217cf7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("recording", sa.Column("progress", sa.SmallInteger(), nullable=True))
    op.add_column(
        "recording",
        sa.Column("estimated_finish_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Recordings already transcribed are complete
    op.execute("UPDATE recording SET progress = 100 WHERE status = 'done'")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("recording", "estimated_finish_at")
    op.drop_column("recording", "progress")
