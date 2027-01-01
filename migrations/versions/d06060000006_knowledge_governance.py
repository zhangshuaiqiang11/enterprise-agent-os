"""Knowledge permissions, clearance and library attributes."""
from alembic import op
import sqlalchemy as sa

revision = "d06060000006"
down_revision = "d06060000005"
branch_labels = depends_on = None

PERMISSIONS = {
    "knowledge:read": "检索知识库",
    "knowledge:write": "创建和修改知识库文档",
    "knowledge:publish": "审核发布和回滚知识版本",
    "knowledge:evaluate": "执行知识检索评估",
    "knowledge:manage_acl": "管理知识库授权与属性策略",
}


def upgrade():
    op.add_column("users", sa.Column("knowledge_clearance", sa.Integer(), nullable=False,
                                     server_default="1"), schema="iam")
    op.add_column("kb_libraries", sa.Column("classification", sa.Integer(), nullable=False,
                                            server_default="1"), schema="iam")
    op.add_column("kb_libraries", sa.Column("allowed_departments", sa.JSON(), nullable=False,
                                            server_default=sa.text("'[]'::json")), schema="iam")
    op.add_column("kb_libraries", sa.Column("expires_at", sa.DateTime(timezone=True)), schema="iam")
    op.add_column("kb_libraries", sa.Column("allow_external", sa.Boolean(), nullable=False,
                                            server_default=sa.false()), schema="iam")
    conn = op.get_bind()
    for code, name in PERMISSIONS.items():
        conn.execute(sa.text("INSERT INTO iam.permissions(code,name) VALUES (:c,:n) ON CONFLICT DO NOTHING"),
                     {"c": code, "n": name})
    # Preserve the previous effective file-based access, including tenant overrides.
    conn.execute(sa.text("""
      INSERT INTO iam.role_permissions(role_code, permission_code)
      SELECT r.code, p.code FROM iam.roles r CROSS JOIN iam.permissions p
      WHERE p.code IN ('knowledge:read','knowledge:write','knowledge:publish',
                       'knowledge:evaluate','knowledge:manage_acl')
        AND EXISTS (SELECT 1 FROM iam.role_permissions x WHERE x.role_code=r.code AND x.permission_code='agent:invoke')
        AND EXISTS (SELECT 1 FROM iam.role_permissions x WHERE x.role_code=r.code AND x.permission_code='file:read')
        AND (p.code='knowledge:read' OR EXISTS
             (SELECT 1 FROM iam.role_permissions x WHERE x.role_code=r.code AND x.permission_code='file:write'))
      ON CONFLICT DO NOTHING
    """))
    conn.execute(sa.text("""
      WITH old AS (
        SELECT t.id tenant_id, r.code role_code, p.code permission_code,
          (COALESCE((SELECT enabled FROM iam.tenant_role_permission_overrides o
             WHERE o.tenant_id=t.id AND o.role_code=r.code AND o.permission_code='agent:invoke'),
             EXISTS(SELECT 1 FROM iam.role_permissions x WHERE x.role_code=r.code AND x.permission_code='agent:invoke'))
           AND COALESCE((SELECT enabled FROM iam.tenant_role_permission_overrides o
             WHERE o.tenant_id=t.id AND o.role_code=r.code AND o.permission_code='file:read'),
             EXISTS(SELECT 1 FROM iam.role_permissions x WHERE x.role_code=r.code AND x.permission_code='file:read'))
           AND (p.code='knowledge:read' OR COALESCE((SELECT enabled FROM iam.tenant_role_permission_overrides o
             WHERE o.tenant_id=t.id AND o.role_code=r.code AND o.permission_code='file:write'),
             EXISTS(SELECT 1 FROM iam.role_permissions x WHERE x.role_code=r.code AND x.permission_code='file:write')))) AS enabled
        FROM iam.tenants t CROSS JOIN iam.roles r CROSS JOIN iam.permissions p
        WHERE p.code IN ('knowledge:read','knowledge:write','knowledge:publish',
                         'knowledge:evaluate','knowledge:manage_acl')
      )
      INSERT INTO iam.tenant_role_permission_overrides(tenant_id,role_code,permission_code,enabled)
      SELECT tenant_id,role_code,permission_code,enabled FROM old
      WHERE enabled <> EXISTS (SELECT 1 FROM iam.role_permissions x
        WHERE x.role_code=old.role_code AND x.permission_code=old.permission_code)
      ON CONFLICT DO NOTHING
    """))


def downgrade():
    # Keep permission assignments so a downgrade cannot erase later IAM changes.
    for column in ("allow_external", "expires_at", "allowed_departments", "classification"):
        op.drop_column("kb_libraries", column, schema="iam")
    op.drop_column("users", "knowledge_clearance", schema="iam")
