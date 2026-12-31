from sqlalchemy import exists, select

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import DepartmentCaseGrant


class DepartmentCaseRepository:

    def __init__(self, db: AsyncSession):
        self.db = db

    async def has_grant(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        case_id: str,
        user_id: str,
        action: str = "dept:run",
    ) -> bool:
        statement = select(
            exists().where(
                DepartmentCaseGrant.tenant_id == tenant_id,
                DepartmentCaseGrant.agent_id == agent_id,
                DepartmentCaseGrant.case_id == case_id,
                DepartmentCaseGrant.user_id == user_id,
                DepartmentCaseGrant.action == action,
            )
        )
        result = await self.db.execute(statement)
        return bool(result.scalar())
