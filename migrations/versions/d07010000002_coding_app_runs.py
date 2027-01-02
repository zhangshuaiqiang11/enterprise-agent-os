"""Track owner-scoped ephemeral application preview runs."""

import os

import sqlalchemy as sa
from alembic import op


revision = "d07010000002"
down_revision = "d07010000001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "coding_app_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=False),
        sa.Column("source_file_id", sa.String(64), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("bundle_file_id", sa.String(64), nullable=True),
        sa.Column("bundle_version", sa.Integer(), nullable=True),
        sa.Column("sandbox_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["owner_id"], ["iam.users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_file_id"], ["iam.asset_files.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["bundle_file_id"], ["iam.asset_files.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("sandbox_id", name="uq_iam_coding_app_runs_sandbox"),
        sa.CheckConstraint(
            "status IN ('building','starting','running','failed','stopped','expired')",
            name="ck_coding_app_runs_status",
        ),
        sa.CheckConstraint("source_version >= 1", name="ck_coding_app_runs_source_version"),
        sa.CheckConstraint(
            "bundle_version IS NULL OR bundle_version >= 1",
            name="ck_coding_app_runs_bundle_version",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_coding_app_runs_tenant_owner_created",
        "coding_app_runs",
        ["tenant_id", "owner_id", "created_at"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_coding_app_runs_status",
        "coding_app_runs",
        ["status"],
        schema="iam",
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.coding_app_runs TO {role}")


def downgrade():
    raise RuntimeError("Coding application runs reference private deliverables and cannot be dropped by downgrade")
