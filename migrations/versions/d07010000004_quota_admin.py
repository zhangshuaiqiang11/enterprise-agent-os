"""Quota policy table for studio, search, gateway and request-window limits."""

import os

import sqlalchemy as sa
from alembic import op


revision = "d07010000004"
down_revision = "d07010000003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "quota_limits",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("tenant_id", sa.String(64), nullable=True),
        sa.Column("user_id", sa.String(64), nullable=True),
        sa.Column("studio_minute", sa.Integer(), nullable=True),
        sa.Column("studio_daily", sa.Integer(), nullable=True),
        sa.Column("search_minute", sa.Integer(), nullable=True),
        sa.Column("gateway_rpm", sa.Integer(), nullable=True),
        sa.Column("gateway_daily_micro_usd", sa.BigInteger(), nullable=True),
        sa.Column("request_tokens", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("scope IN ('global','tenant','user')", name="ck_quota_limits_scope"),
        sa.CheckConstraint(
            "(scope = 'global' AND tenant_id IS NULL AND user_id IS NULL) OR "
            "(scope = 'tenant' AND tenant_id IS NOT NULL AND user_id IS NULL) OR "
            "(scope = 'user' AND tenant_id IS NOT NULL AND user_id IS NOT NULL)",
            name="ck_quota_limits_scope_keys",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["iam.users.id"], ondelete="CASCADE"),
        schema="iam",
    )
    op.create_index(
        "uq_iam_quota_limits_global",
        "quota_limits",
        ["scope"],
        unique=True,
        schema="iam",
        postgresql_where=sa.text("scope = 'global'"),
    )
    op.create_index(
        "uq_iam_quota_limits_tenant",
        "quota_limits",
        ["tenant_id"],
        unique=True,
        schema="iam",
        postgresql_where=sa.text("scope = 'tenant'"),
    )
    op.create_index(
        "uq_iam_quota_limits_user",
        "quota_limits",
        ["tenant_id", "user_id"],
        unique=True,
        schema="iam",
        postgresql_where=sa.text("scope = 'user'"),
    )
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT INTO iam.quota_limits ("
            "id, scope, studio_minute, studio_daily, search_minute, request_tokens"
            ") VALUES ("
            "'quota-global', 'global', 24, 600, 60, 20000"
            ")"
        )
    )
    role = bind.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON iam.quota_limits TO {role}")


def downgrade():
    raise RuntimeError("Quota policy history cannot be dropped by downgrade")
