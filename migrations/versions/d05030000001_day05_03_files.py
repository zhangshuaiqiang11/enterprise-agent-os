"""day05_03 asset files, versions, acl grants and task bindings

Revision ID: d05030000001
Revises: 482513396373
Create Date: 2026-12-25 22:50:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d05030000001"
down_revision: str | Sequence[str] | None = "482513396373"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "asset_files",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(length=64),
            sa.ForeignKey("iam.tenants.id"),
            nullable=False,
        ),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column(
            "owner_id",
            sa.String(length=64),
            sa.ForeignKey("iam.users.id"),
            nullable=False,
        ),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("media_kind", sa.String(length=16), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'draft'"),
        ),
        sa.Column(
            "current_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "media_kind IN ('text', 'document', 'image', 'audio')",
            name="ck_asset_files_media_kind",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_asset_files_status",
        ),
        sa.CheckConstraint(
            "current_version >= 1",
            name="ck_asset_files_version",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_asset_files_tenant_id",
        "asset_files",
        ["tenant_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_asset_files_project_id",
        "asset_files",
        ["project_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_asset_files_owner_id",
        "asset_files",
        ["owner_id"],
        schema="iam",
    )

    op.create_table(
        "asset_file_versions",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column(
            "file_id",
            sa.String(length=64),
            sa.ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("bucket", sa.String(length=128), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False, unique=True),
        sa.Column("etag", sa.String(length=128), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "file_id",
            "version",
            name="uq_asset_file_versions_file_version",
        ),
        sa.CheckConstraint(
            "version >= 1 AND size_bytes >= 0",
            name="ck_asset_file_versions_size",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_asset_file_versions_file_id",
        "asset_file_versions",
        ["file_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_asset_file_versions_tenant_id",
        "asset_file_versions",
        ["tenant_id"],
        schema="iam",
    )
    op.create_index(
        "ix_iam_asset_file_versions_sha256",
        "asset_file_versions",
        ["sha256"],
        schema="iam",
    )

    op.create_table(
        "asset_file_grants",
        sa.Column(
            "file_id",
            sa.String(length=64),
            sa.ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.String(length=64),
            sa.ForeignKey("iam.users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("action", sa.String(length=64), primary_key=True),
        sa.Column("granted_by", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        schema="iam",
    )

    op.create_table(
        "task_file_bindings",
        sa.Column("run_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "file_id",
            sa.String(length=64),
            sa.ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=False),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("pinned_version", sa.Integer(), nullable=False),
        sa.Column("agent_chain", sa.JSON(), nullable=False),
        sa.Column(
            "bound_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "pinned_version >= 1",
            name="ck_task_file_bindings_version",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_task_file_bindings_tenant_id",
        "task_file_bindings",
        ["tenant_id"],
        schema="iam",
    )


def downgrade() -> None:
    op.drop_index("ix_iam_task_file_bindings_tenant_id", table_name="task_file_bindings", schema="iam")
    op.drop_table("task_file_bindings", schema="iam")
    op.drop_table("asset_file_grants", schema="iam")
    op.drop_index("ix_iam_asset_file_versions_sha256", table_name="asset_file_versions", schema="iam")
    op.drop_index("ix_iam_asset_file_versions_tenant_id", table_name="asset_file_versions", schema="iam")
    op.drop_index("ix_iam_asset_file_versions_file_id", table_name="asset_file_versions", schema="iam")
    op.drop_table("asset_file_versions", schema="iam")
    op.drop_index("ix_iam_asset_files_owner_id", table_name="asset_files", schema="iam")
    op.drop_index("ix_iam_asset_files_project_id", table_name="asset_files", schema="iam")
    op.drop_index("ix_iam_asset_files_tenant_id", table_name="asset_files", schema="iam")
    op.drop_table("asset_files", schema="iam")
