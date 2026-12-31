from sqlalchemy import select, exists, or_
from sqlalchemy.orm import aliased

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    Agent,
    TenantAgent,
    ManagedAgent,
)


class AgentRepository:

    def __init__(
        self,
        db: AsyncSession,
    ):
        self.db = db

    async def list_enabled(
        self,
        tenant_id: str,
        capability: str | None = None,
        agent_id: str | None = None,
    ) -> list[Agent]:

        template = aliased(Agent)
        template_link = aliased(TenantAgent)
        template_available = (select(template.id).join(template_link, template_link.agent_id == template.id)
            .where(template.id == ManagedAgent.template_id, template.enabled.is_(True),
                   template_link.tenant_id == tenant_id, template_link.enabled.is_(True)).exists())

        statement = (
            select(Agent)
            .join(
                TenantAgent,
                TenantAgent.agent_id == Agent.id,
            )
            .outerjoin(ManagedAgent, ManagedAgent.agent_id == Agent.id)
            .where(
                or_(ManagedAgent.agent_id.is_(None),
                    (ManagedAgent.tenant_id == tenant_id) & template_available),
                TenantAgent.tenant_id == tenant_id,
                TenantAgent.enabled.is_(True),
                Agent.enabled.is_(True),
            )
            .order_by(Agent.id)
        )

        if capability is not None:

            statement = statement.where(Agent.capability == capability)

        if agent_id is not None:

            statement = statement.where(Agent.id == agent_id)

        result = await self.db.execute(statement)

        return list(result.scalars().all())
