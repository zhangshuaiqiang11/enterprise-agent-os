"""Store vector backend settings; existing libraries retain PostgreSQL."""
from alembic import op
import sqlalchemy as sa

revision = "d06060000007"
down_revision = "d06060000006"
branch_labels = depends_on = None


def upgrade():
    op.add_column("kb_libraries", sa.Column("vector_store", sa.String(20), nullable=False,
                                          server_default="postgres"), schema="iam")
    op.add_column("kb_libraries", sa.Column("vector_config", sa.JSON(), nullable=False,
                                          server_default=sa.text("'{}'::json")), schema="iam")
    op.add_column("kb_passages", sa.Column("context", sa.Text()), schema="iam")


def downgrade():
    op.drop_column("kb_passages", "context", schema="iam")
    op.drop_column("kb_libraries", "vector_config", schema="iam")
    op.drop_column("kb_libraries", "vector_store", schema="iam")
