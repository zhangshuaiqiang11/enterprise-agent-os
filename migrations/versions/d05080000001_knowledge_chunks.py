"""Versioned evidence for tenant-scoped knowledge search."""

import os

import sqlalchemy as sa
from alembic import op

revision = "d05080000001"
down_revision = "d05070000001"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column(
            "file_id",
            sa.String(64),
            sa.ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("end", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["iam.data_sources.tenant_id", "iam.data_sources.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", "source_id", "file_id", "position", name="uq_kb_position"),
        schema="iam",
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, DELETE ON iam.knowledge_chunks TO {role}")


def downgrade():
    op.drop_table("knowledge_chunks", schema="iam")
