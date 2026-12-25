"""day05_04 execution approvals table for HITL and resume re-auth

Revision ID: d05040000001
Revises: d05030000002
Create Date: 2026-12-25 23:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d05040000001"
down_revision: str | Sequence[str] | None = "d05030000002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "execution_approvals",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column(
            "tenant_id",
            sa.String(length=64),
            sa.ForeignKey("iam.tenants.id"),
            nullable=False,
        ),
        sa.Column(
            "requester_id",
            sa.String(length=64),
            sa.ForeignKey("iam.users.id"),
            nullable=False,
        ),
        sa.Column(
            "reviewer_id",
            sa.String(length=64),
            sa.ForeignKey("iam.users.id"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_resource", sa.String(length=255), nullable=False),
        sa.Column(
            "file_id",
            sa.String(length=64),
            sa.ForeignKey("iam.asset_files.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("pinned_version", sa.Integer(), nullable=True),
        sa.Column("agent_chain", sa.JSON(), nullable=False),
        sa.Column("required_permissions", sa.JSON(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("payload_digest", sa.String(length=64), nullable=False),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column(
            "require_independent_reviewer",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "summary",
            sa.String(length=500),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("decision_reason", sa.String(length=64), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high', 'critical')",
            name="ck_execution_approvals_risk",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'deferred', 'blocked', 'completed')",
            name="ck_execution_approvals_status",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_execution_approvals_run_id",
        "execution_approvals",
        ["run_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_execution_approvals_tenant_id",
        "execution_approvals",
        ["tenant_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_execution_approvals_requester_id",
        "execution_approvals",
        ["requester_id"],
        schema="iam",
    )


def downgrade() -> None:
    op.drop_index("ix_iam_execution_approvals_requester_id", table_name="execution_approvals", schema="iam")
    op.drop_index("ix_iam_execution_approvals_tenant_id", table_name="execution_approvals", schema="iam")
    op.drop_index("ix_iam_execution_approvals_run_id", table_name="execution_approvals", schema="iam")
    op.drop_table("execution_approvals", schema="iam")
