from sqlalchemy import select

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    Agent,
    TenantAgent,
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

        statement = (
            select(Agent)
            .join(
                TenantAgent,
                TenantAgent.agent_id == Agent.id,
            )
            .where(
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
