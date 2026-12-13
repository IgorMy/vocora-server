"""add model_check table

Revision ID: cc7297217cf7
Revises: 9d953a8e9616
Create Date: 2026-12-06 18:56:56.435496

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "cc7297217cf7"
down_revision: str | Sequence[str] | None = "9d953a8e9616"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_check",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("model", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_model_check_created_at"), "model_check", ["created_at"], unique=False
    )
    op.create_index(op.f("ix_model_check_kind"), "model_check", ["kind"], unique=False)
    op.create_index(
        op.f("ix_model_check_model"), "model_check", ["model"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_model_check_model"), table_name="model_check")
    op.drop_index(op.f("ix_model_check_kind"), table_name="model_check")
    op.drop_index(op.f("ix_model_check_created_at"), table_name="model_check")
    op.drop_table("model_check")
