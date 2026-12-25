"""Grant the application role the file operations required by the API.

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
    # These grants cover FileService operations. The application does not delete files.
    for table in ("asset_files", "task_file_bindings"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE iam.{table} TO {role}")
    for table in ("asset_file_versions", "asset_file_grants"):
        op.execute(f"GRANT SELECT, INSERT ON TABLE iam.{table} TO {role}")


def downgrade() -> None:
    # Do not revoke privileges that may have predated this migration. Role
    # privilege removal must be handled by the database administrator.
    pass
