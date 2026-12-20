from sqlalchemy import select

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    User,
    Tenant,
    UserRole,
    RolePermission,
    ReviewTask,
)


class UserRepository:

    def __init__(self, db: AsyncSession):

        self.db = db

    async def get_by_username(self, username: str) -> User | None:

        statement = (
            select(User)
            .join(Tenant, User.tenant_id == Tenant.id)
            .where(
                User.username == username,
                User.is_active.is_(True),
                Tenant.is_active.is_(True),
            )
        )

        return await self.db.scalar(statement)

    async def get_by_id(self, user_id: str) -> User | None:

        statement = (
            select(User)
            .join(Tenant, User.tenant_id == Tenant.id)
            .where(
                User.id == user_id, User.is_active.is_(True), Tenant.is_active.is_(True)
            )
        )

        return await self.db.scalar(statement)

    async def get_roles(self, user_id: str) -> list[str]:

        statement = select(UserRole.role_code).where(UserRole.user_id == user_id)

        result = await self.db.scalars(statement)

        return list(result)

    async def get_permissions(self, user_id: str) -> list[str]:

        statement = (
            select(RolePermission.permission_code)
            .join(UserRole, RolePermission.role_code == UserRole.role_code)
            .where(UserRole.user_id == user_id)
            .distinct()
        )

        result = await self.db.scalars(statement)

        return list(result)

    async def get_review(self, review_id: str, tenant_id: str) -> ReviewTask | None:

        statement = select(ReviewTask).where(
            ReviewTask.id == review_id, ReviewTask.tenant_id == tenant_id
        )

        return await self.db.scalar(statement)
