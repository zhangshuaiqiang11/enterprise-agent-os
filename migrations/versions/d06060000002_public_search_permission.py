"""Explicit permission for sending opt-in public search terms off-platform."""
from alembic import op

revision = "d06060000002"
down_revision = "d06060000001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("INSERT INTO iam.permissions(code, name) VALUES ('web:search', '公开互联网搜索') ON CONFLICT DO NOTHING")
    # Grant only to the existing advisor role, not all agent users.
    op.execute("INSERT INTO iam.role_permissions(role_code, permission_code) SELECT code, 'web:search' FROM iam.roles WHERE code = 'advisor' ON CONFLICT DO NOTHING")


def downgrade():
    op.execute("DELETE FROM iam.role_permissions WHERE permission_code = 'web:search'")
    op.execute("DELETE FROM iam.permissions WHERE code = 'web:search'")
