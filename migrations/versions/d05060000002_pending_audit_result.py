"""Keep the report private until the sandbox is confirmed gone."""
import sqlalchemy as sa
from alembic import op

revision = "d05060000002"
down_revision = "d05060000001"
branch_labels = depends_on = None


def upgrade():
    op.add_column("audit_attempts", sa.Column("result", sa.JSON(), nullable=True), schema="iam")


def downgrade():
    op.drop_column("audit_attempts", "result", schema="iam")
