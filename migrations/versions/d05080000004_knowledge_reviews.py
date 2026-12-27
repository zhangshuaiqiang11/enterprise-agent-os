"""Keep per-run human judgements separate from immutable reports."""
import os

import sqlalchemy as sa
from alembic import op

revision = "d05080000004"
down_revision = "d05080000003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "knowledge_reviews",
        sa.Column("run_id", sa.String(32), sa.ForeignKey("iam.knowledge_evaluation_runs.id"), primary_key=True),
        sa.Column("case_id", sa.String(32), sa.ForeignKey("iam.knowledge_evaluation_cases.id"), primary_key=True),
        sa.Column("label", sa.String(32), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="iam",
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.knowledge_reviews TO {role}")


def downgrade():
    op.drop_table("knowledge_reviews", schema="iam")
