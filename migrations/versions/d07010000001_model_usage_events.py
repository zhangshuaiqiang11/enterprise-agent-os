"""Persist per-call token, price, and latency observations without chat text."""

import os

import sqlalchemy as sa
from alembic import op


revision = "d07010000001"
down_revision = "d06060000011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "model_usage_events",
        sa.Column("call_id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=False),
        sa.Column("conversation_id", sa.String(32), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("stage", sa.String(64), nullable=False),
        sa.Column("model", sa.String(100), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_micro_usd", sa.BigInteger(), nullable=True),
        sa.Column("cost_basis", sa.String(32), nullable=False),
        sa.Column("elapsed_ms", sa.Float(), nullable=True),
        sa.Column("ttft_ms", sa.Float(), nullable=True),
        sa.Column("e2e_first_token_ms", sa.Float(), nullable=True),
        sa.Column("tpot_ms", sa.Float(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_id"], ["iam.studio_runs.id"], ondelete="CASCADE"),
        sa.CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="ck_model_usage_input_tokens"),
        sa.CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="ck_model_usage_output_tokens"),
        sa.CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name="ck_model_usage_total_tokens"),
        sa.CheckConstraint("cost_micro_usd IS NULL OR cost_micro_usd >= 0", name="ck_model_usage_cost"),
        schema="iam",
    )
    for name, columns in (
        ("ix_iam_model_usage_tenant_created", ["tenant_id", "created_at"]),
        ("ix_iam_model_usage_tenant_conversation", ["tenant_id", "conversation_id", "created_at"]),
        ("ix_iam_model_usage_tenant_stage_created", ["tenant_id", "stage", "created_at"]),
    ):
        op.create_index(name, "model_usage_events", columns, schema="iam")
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT ON iam.model_usage_events TO {role}")


def downgrade():
    raise RuntimeError("Cost telemetry contains historical billing evidence and cannot be dropped by downgrade")

