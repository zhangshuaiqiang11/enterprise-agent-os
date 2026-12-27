"""Persist bounded, tenant-scoped data-source operational metrics."""

import os

import sqlalchemy as sa
from alembic import op

revision = "d05080000002"
down_revision = "d05080000001"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "data_source_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("table_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("column_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "action IN ('register','test','discover','grant','revoke')",
            name="ck_data_source_event_action",
        ),
        sa.CheckConstraint("status IN ('success','failed')", name="ck_data_source_event_status"),
        sa.CheckConstraint("duration_ms >= 0", name="ck_data_source_event_duration"),
        schema="iam",
    )
    op.create_index(
        "ix_iam_data_source_events_tenant_id", "data_source_events", ["tenant_id"], schema="iam"
    )
    op.create_index(
        "ix_iam_data_source_events_source_id", "data_source_events", ["source_id"], schema="iam"
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT ON iam.data_source_events TO {role}")


def downgrade():
    op.drop_index("ix_iam_data_source_events_source_id", table_name="data_source_events", schema="iam")
    op.drop_index("ix_iam_data_source_events_tenant_id", table_name="data_source_events", schema="iam")
    op.drop_table("data_source_events", schema="iam")
