"""Bring the previously manually provisioned Agent Run table under migrations."""
import os
from alembic import op
from packages.database.models import AgentRun

revision = "d06060000010"
down_revision = "d06060000009"
branch_labels = None
depends_on = None


def upgrade():
    AgentRun.__table__.create(op.get_bind(), checkfirst=True)
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON iam.agent_runs TO {role}")


def downgrade():
    # The table may predate Alembic and contain live runs. Preserve its data.
    pass
