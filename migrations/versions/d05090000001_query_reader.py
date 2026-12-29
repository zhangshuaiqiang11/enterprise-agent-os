"""Bounded SQL analytics, PostgreSQL 16+ role membership options."""
import os

import sqlalchemy as sa
from alembic import op

revision = "d05090000001"
down_revision = "d05080000005"
branch_labels = depends_on = None


def _roles():
    conn = op.get_bind()
    oid = conn.scalar(sa.text("SELECT oid FROM pg_database WHERE datname=current_database()"))
    app = conn.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    return app, f"ea_query_{int(oid)}"


def upgrade():
    app, reader = _roles()
    # Never adopt a pre-existing cluster role with unknown privileges.
    op.execute(f"CREATE ROLE {reader} NOLOGIN NOINHERIT")
    op.execute(f"GRANT USAGE ON SCHEMA iam TO {reader}")
    for table, columns in {
        "quotes": "id, tenant_id, status, title, price_cents",
        "quote_grants": "quote_id, user_id, action",
        "asset_files": "tenant_id, owner_id, status, media_kind",
    }.items():
        op.execute(f"GRANT SELECT ({columns}) ON iam.{table} TO {reader}")
    op.execute(f"GRANT {reader} TO {app} WITH INHERIT FALSE, SET TRUE")
    op.create_table(
        "query_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(48), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema="iam",
    )
    op.create_index("ix_query_events_tenant_time", "query_events", ["tenant_id", "created_at"], schema="iam")
    op.execute(f"GRANT SELECT, INSERT ON iam.query_events TO {app}")


def downgrade():
    app, reader = _roles()
    op.drop_table("query_events", schema="iam")
    op.execute(f"REVOKE {reader} FROM {app}")
    for table in ("quotes", "quote_grants", "asset_files"):
        op.execute(f"REVOKE ALL PRIVILEGES ON iam.{table} FROM {reader}")
    op.execute(f"REVOKE USAGE ON SCHEMA iam FROM {reader}")
    op.execute(f"DROP ROLE {reader}")
