"""Add per-user ACL grants for department lab cases."""

import os

import sqlalchemy as sa
from alembic import op

revision = "d06060000001"
down_revision = "d05100000001"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "department_case_grants",
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("agent_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["iam.tenants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["iam.users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["action"], ["iam.permissions.code"]),
        sa.PrimaryKeyConstraint(
            "tenant_id", "agent_id", "case_id", "user_id", "action"
        ),
        schema="iam",
    )
    op.create_index(
        "ix_iam_department_case_grants_user_id",
        "department_case_grants",
        ["user_id"],
        unique=False,
        schema="iam",
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT ON TABLE iam.department_case_grants TO {role}")


def downgrade():
    op.drop_index(
        "ix_iam_department_case_grants_user_id",
        table_name="department_case_grants",
        schema="iam",
    )
    op.drop_table("department_case_grants", schema="iam")
