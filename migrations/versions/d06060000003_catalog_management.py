"""Tenant-owned agent aliases and navigation preferences."""
import os
import sqlalchemy as sa
from alembic import op
revision = "d06060000003"
down_revision = "d06060000002"
branch_labels = depends_on = None


def upgrade():
    op.create_table("managed_agents",
        sa.Column("agent_id", sa.String(100), sa.ForeignKey("iam.agents.id"), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("iam.tenants.id"), nullable=False, index=True),
        sa.Column("template_id", sa.String(100), nullable=False), schema="iam")
    op.create_table("navigation_preferences",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("iam.tenants.id"), primary_key=True),
        sa.Column("settings", sa.JSON, nullable=False), schema="iam")
    op.create_table("tenant_role_permission_overrides",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("iam.tenants.id"), primary_key=True),
        sa.Column("role_code", sa.String(64), sa.ForeignKey("iam.roles.code"), primary_key=True),
        sa.Column("permission_code", sa.String(128), sa.ForeignKey("iam.permissions.code"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False), schema="iam")
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    # Agent records are global. Only managed records are mutated by the API.
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.agents, iam.tenant_agents, iam.managed_agents, iam.navigation_preferences, iam.tenant_role_permission_overrides TO {role}")


def downgrade():
    op.drop_table("tenant_role_permission_overrides", schema="iam")
    op.drop_table("navigation_preferences", schema="iam")
    op.drop_table("managed_agents", schema="iam")
