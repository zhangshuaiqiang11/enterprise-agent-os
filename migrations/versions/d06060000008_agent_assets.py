"""Versioned agent composition and sanitized execution receipts."""
import os
from alembic import op
from packages.governance.asset_models import AgentAsset, AgentRelease, AgentReceipt

revision = "d06060000008"
down_revision = "d06060000007"
branch_labels = None
depends_on = None


def upgrade():
    for model in (AgentAsset, AgentRelease, AgentReceipt):
        model.__table__.create(op.get_bind())
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.agent_assets, iam.agent_releases TO {role}")
    op.execute(f"GRANT SELECT, INSERT ON iam.agent_receipts TO {role}")


def downgrade():
    for model in (AgentReceipt, AgentRelease, AgentAsset):
        model.__table__.drop(op.get_bind())
