"""Tenant-owned reusable prompt skills."""
import os
from alembic import op
from packages.governance.platform_models import CustomSkill

revision = "d06060000011"
down_revision = "d06060000010"
branch_labels = None
depends_on = None


def upgrade():
    CustomSkill.__table__.create(op.get_bind())
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.custom_skills TO {role}")


def downgrade():
    raise RuntimeError("Custom skills may contain live data. Export and remove them through an approved migration.")
