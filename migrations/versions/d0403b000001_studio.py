"""Add local runtime studio."""

from alembic import op

import sqlalchemy as sa

revision = "d0403b000001"

down_revision = "a1130bc3df98"

branch_labels = None

depends_on = None


def upgrade():

    op.create_table(
        "studio_runs",
        sa.Column(
            "id",
            sa.String(32),
            primary_key=True,
        ),
        sa.Column(
            "tenant",
            sa.String(64),
            nullable=False,
        ),
        sa.Column(
            "owner",
            sa.String(64),
            nullable=False,
        ),
        sa.Column(
            "thread",
            sa.String(128),
            nullable=True,
        ),
        sa.Column(
            "updated",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "doc",
            sa.JSON(),
            nullable=False,
        ),
        schema="iam",
    )

    for field in (
        "tenant",
        "thread",
        "updated",
    ):

        op.create_index(
            f"ix_iam_studio_runs_{field}",
            "studio_runs",
            [field],
            schema="iam",
        )

    # 授予现有平台应用账号必要的表权限
    import os

    username = os.environ["PLATFORM_DB_USER"]

    dialect = op.get_bind().dialect

    quoted = dialect.identifier_preparer.quote(username)

    op.execute(f"GRANT SELECT, INSERT, UPDATE " f"ON TABLE iam.studio_runs TO {quoted}")


def downgrade():

    op.drop_table(
        "studio_runs",
        schema="iam",
    )
