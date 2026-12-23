"""Add isolated agent preferences."""

import os

from alembic import op

import sqlalchemy as sa

revision = "d04060000001"

down_revision = "d0403b000001"

branch_labels = None

depends_on = None


def upgrade():

    op.create_table(
        "agent_preference",
        sa.Column(
            "tenant",
            sa.String(64),
            primary_key=True,
        ),
        sa.Column(
            "owner",
            sa.String(64),
            primary_key=True,
        ),
        sa.Column(
            "live",
            sa.Boolean(),
            primary_key=True,
        ),
        sa.Column(
            "role",
            sa.String(16),
            primary_key=True,
        ),
        sa.Column(
            "agent",
            sa.String(32),
            primary_key=True,
        ),
        sa.Column(
            "choice",
            sa.String(24),
            nullable=False,
        ),
        sa.Column(
            "expires",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        schema="iam",
    )

    # 给现有平台数据库账号授权

    user = op.get_bind().dialect.identifier_preparer.quote(
        os.environ["PLATFORM_DB_USER"]
    )

    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE " "ON iam.agent_preference " f"TO {user}"
    )


def downgrade():

    op.drop_table(
        "agent_preference",
        schema="iam",
    )
