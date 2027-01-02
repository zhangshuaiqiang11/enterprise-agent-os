"""Sandbox inventory, per-user ACL, recycle policy, templates and secret metadata."""

import os

import sqlalchemy as sa
from alembic import op


revision = "d07010000003"
down_revision = "d07010000002"
branch_labels = None
depends_on = None

PERMISSIONS = (
    ("sandbox:read", "查看沙箱列表与状态"),
    ("sandbox:inspect", "查看沙箱文件、日志与指标"),
    ("sandbox:create", "创建调试沙箱"),
    ("sandbox:operate", "暂停、恢复、续期或停止沙箱"),
    ("sandbox:destroy", "销毁沙箱"),
    ("sandbox:grant", "按人授予沙箱权限"),
    ("sandbox:admin", "管理本租户全部沙箱与回收策略"),
    ("sandbox:secret", "注入或轮换沙箱凭据元数据"),
    ("sandbox:execute", "在授权链路中执行沙箱任务"),
)

ROLE_GRANTS = (
    *[("advisor", code) for code, _ in PERMISSIONS if code != "sandbox:admin"],
    *[("file_admin", code) for code in (
        "sandbox:read", "sandbox:inspect", "sandbox:operate", "sandbox:destroy", "sandbox:execute",
    )],
    *[("iam_admin", code) for code, _ in PERMISSIONS],
)


def upgrade():
    op.create_table(
        "sandbox_instances",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("sandbox_id", sa.String(128), nullable=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("image", sa.String(256), nullable=True),
        sa.Column("cpu", sa.String(16), nullable=True),
        sa.Column("memory", sa.String(16), nullable=True),
        sa.Column("ttl_seconds", sa.Integer(), nullable=True),
        sa.Column("source_ref", sa.String(64), nullable=True),
        sa.Column("live_state", sa.String(24), nullable=True),
        sa.Column("orphan", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("note", sa.String(256), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destroyed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["owner_id"], ["iam.users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("sandbox_id", name="uq_iam_sandbox_instances_sandbox"),
        sa.CheckConstraint(
            "kind IN ('audit','coding_build','coding_preview','debug')",
            name="ck_sandbox_instances_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending','running','paused','stopping','terminated','failed','expired','unknown')",
            name="ck_sandbox_instances_status",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_sandbox_instances_tenant_owner_created",
        "sandbox_instances",
        ["tenant_id", "owner_id", "created_at"],
        schema="iam",
    )
    op.create_index("ix_iam_sandbox_instances_status", "sandbox_instances", ["status"], schema="iam")

    op.create_table(
        "sandbox_grants",
        sa.Column("instance_id", sa.String(32), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("granted_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["instance_id"], ["iam.sandbox_instances.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["iam.users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["action"], ["iam.permissions.code"]),
        sa.PrimaryKeyConstraint("instance_id", "user_id", "action"),
        schema="iam",
    )
    op.create_index("ix_iam_sandbox_grants_user_id", "sandbox_grants", ["user_id"], schema="iam")

    op.create_table(
        "sandbox_policies",
        sa.Column("tenant_id", sa.String(64), primary_key=True),
        sa.Column("audit_ttl_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("build_ttl_seconds", sa.Integer(), nullable=False, server_default="420"),
        sa.Column("preview_ttl_seconds", sa.Integer(), nullable=False, server_default="600"),
        sa.Column("debug_ttl_seconds", sa.Integer(), nullable=False, server_default="600"),
        sa.Column("max_ttl_seconds", sa.Integer(), nullable=False, server_default="600"),
        sa.Column("user_concurrency", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("tenant_concurrency", sa.Integer(), nullable=False, server_default="12"),
        sa.Column("auto_reclaim", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("secret_ttl_seconds", sa.Integer(), nullable=False, server_default="600"),
        sa.Column("updated_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"], ondelete="CASCADE"),
        schema="iam",
    )

    op.create_table(
        "sandbox_templates",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("image", sa.String(256), nullable=False),
        sa.Column("cpu", sa.String(16), nullable=False, server_default="1"),
        sa.Column("memory", sa.String(16), nullable=False, server_default="512Mi"),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False, server_default="600"),
        sa.Column("network_default", sa.String(8), nullable=False, server_default="deny"),
        sa.Column("entrypoint", sa.JSON(), nullable=False, server_default=sa.text("'[\"sleep\",\"600\"]'::json")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["iam.users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_iam_sandbox_templates_tenant_name"),
        schema="iam",
    )

    op.create_table(
        "sandbox_secrets",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("instance_id", sa.String(32), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["instance_id"], ["iam.sandbox_instances.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["iam.users.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("instance_id", "name", name="uq_iam_sandbox_secrets_instance_name"),
        sa.CheckConstraint("status IN ('active','expired','revoked')", name="ck_sandbox_secrets_status"),
        schema="iam",
    )

    op.create_table(
        "sandbox_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("instance_id", sa.String(32), nullable=True),
        sa.Column("actor_user_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"], ondelete="CASCADE"),
        sa.CheckConstraint("result IN ('allow','deny','error')", name="ck_sandbox_events_result"),
        schema="iam",
    )
    op.create_index(
        "ix_iam_sandbox_events_tenant_created",
        "sandbox_events",
        ["tenant_id", "created_at"],
        schema="iam",
    )

    bind = op.get_bind()
    for code, name in PERMISSIONS:
        bind.execute(
            sa.text(
                "INSERT INTO iam.permissions (code, name) VALUES (:code, :name) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "name": name},
        )
    for role_code, permission_code in ROLE_GRANTS:
        bind.execute(
            sa.text(
                "INSERT INTO iam.role_permissions (role_code, permission_code) "
                "VALUES (:role_code, :permission_code) ON CONFLICT DO NOTHING"
            ),
            {"role_code": role_code, "permission_code": permission_code},
        )

    bind.execute(sa.text("""
        INSERT INTO iam.sandbox_instances (
            id, sandbox_id, tenant_id, owner_id, kind, name, status, source_ref,
            expires_at, created_at, updated_at, metadata_json
        )
        SELECT
            id, sandbox_id, tenant_id, owner_id, 'coding_preview',
            'Coding 预览 ' || id, 
            CASE status
                WHEN 'running' THEN 'running'
                WHEN 'failed' THEN 'failed'
                WHEN 'expired' THEN 'expired'
                ELSE 'terminated'
            END,
            id, expires_at, created_at, updated_at, '{}'::json
        FROM iam.coding_app_runs
        WHERE sandbox_id IS NOT NULL
        ON CONFLICT (sandbox_id) DO NOTHING
    """))

    role = bind.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    for table in (
        "sandbox_instances", "sandbox_grants", "sandbox_policies",
        "sandbox_templates", "sandbox_secrets", "sandbox_events",
    ):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON iam.{table} TO {role}")


def downgrade():
    raise RuntimeError("Sandbox inventory and grants cannot be dropped by downgrade")
