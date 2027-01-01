"""Durable capability governance, workflows and evaluation evidence."""
import os
from alembic import op
from packages.governance.platform_models import CapabilityRegistration, WorkflowRun, PlatformEvidence

revision = "d06060000009"
down_revision = "d06060000008"
branch_labels = None
depends_on = None


def upgrade():
    for model in (CapabilityRegistration, WorkflowRun, PlatformEvidence):
        model.__table__.create(op.get_bind())
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.capability_registrations, iam.governed_workflow_runs, iam.platform_evidence TO {role}")


def downgrade():
    for model in (PlatformEvidence, WorkflowRun, CapabilityRegistration):
        model.__table__.drop(op.get_bind())
