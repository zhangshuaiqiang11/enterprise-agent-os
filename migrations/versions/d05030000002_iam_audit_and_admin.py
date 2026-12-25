"""add iam_audit_logs table

Revision ID: d05030000002
Revises: d05030000001
Create Date: 2026-12-25 23:08:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d05030000002"
down_revision: str | Sequence[str] | None = "d05030000001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "iam_audit_logs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_iam_audit_logs_tenant_id",
        "iam_audit_logs",
        ["tenant_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_iam_audit_logs_actor_user_id",
        "iam_audit_logs",
        ["actor_user_id"],
        schema="iam",
    )


def downgrade() -> None:
    op.drop_index("ix_iam_iam_audit_logs_actor_user_id", table_name="iam_audit_logs", schema="iam")
    op.drop_index("ix_iam_iam_audit_logs_tenant_id", table_name="iam_audit_logs", schema="iam")
    op.drop_table("iam_audit_logs", schema="iam")
