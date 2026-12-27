"""Tenant data sources, schema snapshots, grants and file metadata."""

import os

import sqlalchemy as sa
from alembic import op

revision = "d05070000001"
down_revision = "d05060000002"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "file_records",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False, index=True),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("object_key", sa.String(512), nullable=False, unique=True),
        sa.Column("content_type", sa.String(128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, index=True, server_default="uploaded"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "status IN ('uploaded','scanning','ready','archived','deleted')",
            name="ck_file_records_status",
        ),
        schema="iam",
    )
    op.create_table(
        "data_sources",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("iam.tenants.id"), nullable=False),
        sa.Column("owner_id", sa.String(64), sa.ForeignKey("iam.users.id"), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("connection_ref", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("schema_snapshot", sa.JSON(), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_source_tenant_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_source_tenant_name"),
        sa.UniqueConstraint("tenant_id", "kind", "connection_ref", name="uq_source_connector"),
        sa.CheckConstraint("kind IN ('postgresql','minio','sqlite')", name="ck_source_kind"),
        sa.CheckConstraint(
            "status IN ('registered','connected','ready','failed')", name="ck_source_status"
        ),
        schema="iam",
    )
    op.create_table(
        "data_source_grants",
        sa.Column("tenant_id", sa.String(64), primary_key=True),
        sa.Column("source_id", sa.String(64), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(64),
            sa.ForeignKey("iam.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["iam.data_sources.tenant_id", "iam.data_sources.id"],
            ondelete="CASCADE",
        ),
        schema="iam",
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.data_sources, iam.file_records TO {role}")
    op.execute(f"GRANT SELECT, INSERT, DELETE ON iam.data_source_grants TO {role}")
    op.execute("""
        INSERT INTO iam.permissions(code,name) VALUES ('data:manage','管理租户数据源')
        ON CONFLICT DO NOTHING
    """)
    op.execute("""
        INSERT INTO iam.role_permissions(role_code,permission_code)
        SELECT code, 'data:manage' FROM iam.roles WHERE code='iam_admin'
        ON CONFLICT DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM iam.role_permissions WHERE permission_code='data:manage'")
    op.execute("DELETE FROM iam.permissions WHERE code='data:manage'")
    op.drop_table("data_source_grants", schema="iam")
    op.drop_table("data_sources", schema="iam")
    op.drop_table("file_records", schema="iam")
