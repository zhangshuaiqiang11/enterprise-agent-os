"""Durable outbox, lease and cleanup state for each sandbox audit attempt."""
import os

import sqlalchemy as sa
from alembic import op

revision = "d05060000001"
down_revision = "d05050000001"
branch_labels = depends_on = None


def upgrade():
    # Older workers have no per-attempt metadata. Do not orphan them on upgrade.
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM iam.studio_runs
                     WHERE doc->'state'->>'job_status' IN ('queued','running','partial')
                       AND coalesce(doc->>'deleted','false') <> 'true') THEN
            RAISE EXCEPTION 'Drain existing audit jobs and reconcile partial sandboxes before upgrading';
          END IF;
        END $$;
    """)
    op.create_table(
        "audit_attempts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("run_id", sa.String(32), sa.ForeignKey("iam.studio_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("namespace", sa.String(64), nullable=False),
        sa.Column("request_key", sa.String(64), unique=True),
        sa.Column("retry_of", sa.String(32)),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("bindings", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error", sa.String(80)),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("wake_at", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("sandbox_phase", sa.String(16), nullable=False),
        sa.Column("sandbox_id", sa.String(128)),
        sa.Column("watch_until", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("run_id", "number", name="uq_audit_round"),
        sa.CheckConstraint("number >= 1", name="ck_audit_round"),
        schema="iam",
    )
    op.create_index("ix_attempts_due", "audit_attempts", ["namespace", "wake_at"], schema="iam")
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE iam.audit_attempts TO {role}")


def downgrade():
    op.drop_table("audit_attempts", schema="iam")
