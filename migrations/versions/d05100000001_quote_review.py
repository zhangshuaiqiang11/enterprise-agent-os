"""Permit the application to persist independent quote-analysis approvals."""
import os

from alembic import op

revision = "d05100000001"
down_revision = "d05090000001"
branch_labels = depends_on = None


def upgrade():
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT INSERT ON iam.execution_approvals TO {role}")


def downgrade():
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"REVOKE INSERT ON iam.execution_approvals FROM {role}")
