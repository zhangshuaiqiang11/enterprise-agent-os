"""Bind human gold answers to the exact published versions they reference."""
import sqlalchemy as sa
from alembic import op

revision = "d05080000005"
down_revision = "d05080000004"
branch_labels = None
depends_on = None


def upgrade():
    # Unknown legacy versions must be re-labelled, not silently assigned to today's files.
    op.add_column("knowledge_evaluation_cases", sa.Column("expected_versions", sa.JSON(),
                  nullable=False, server_default=sa.text("'{}'")), schema="iam")


def downgrade():
    op.drop_column("knowledge_evaluation_cases", "expected_versions", schema="iam")
