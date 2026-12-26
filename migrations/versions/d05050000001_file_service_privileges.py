"""向应用角色授予 API 所需的文件操作权限。

Revision ID: d05050000001
Revises: d05040000001
"""

import os

from alembic import op

revision = "d05050000001"
down_revision = "d05040000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    # 这些授权覆盖 FileService 的操作。应用不会删除文件。
    for table in ("asset_files", "task_file_bindings"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE iam.{table} TO {role}")
    for table in ("asset_file_versions", "asset_file_grants"):
        op.execute(f"GRANT SELECT, INSERT ON TABLE iam.{table} TO {role}")


def downgrade() -> None:
    # 不要撤销可能早于本次迁移就已存在的权限。角色
    # 权限回收须由数据库管理员处理。
    pass
