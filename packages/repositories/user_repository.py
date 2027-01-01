from sqlalchemy import select

from sqlalchemy.ext.asyncio import AsyncSession

from packages.repositories.role_permissions import effective_role_permissions

from packages.database.models import (
    User,
    Tenant,
    Role,
    Permission,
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
            .execution_options(populate_existing=True)
        )

        return await self.db.scalar(statement)

    async def get_roles(self, user_id: str) -> list[str]:

        statement = select(UserRole.role_code).where(UserRole.user_id == user_id)

        result = await self.db.scalars(statement)

        return list(result)

    async def get_permissions(self, user_id: str) -> list[str]:

        tenant_id = await self.db.scalar(select(User.tenant_id).where(User.id == user_id))
        if tenant_id is None:
            return []
        roles = await self.get_roles(user_id)
        permissions = await effective_role_permissions(self.db, tenant_id)
        return sorted({permission for role in roles for permission in permissions.get(role, set())})


    async def get_review(self, review_id: str, tenant_id: str) -> ReviewTask | None:

        statement = select(ReviewTask).where(
            ReviewTask.id == review_id, ReviewTask.tenant_id == tenant_id
        )

        return await self.db.scalar(statement)

    async def list_reviews(self, tenant_id: str) -> list[ReviewTask]:

        statement = (
            select(ReviewTask)
            .where(ReviewTask.tenant_id == tenant_id)
            .order_by(ReviewTask.id)
        )

        result = await self.db.scalars(statement)

        return list(result)

    async def get_tenant(self, tenant_id: str) -> Tenant | None:

        return await self.db.get(Tenant, tenant_id)

    async def get_role_names(self, codes: tuple[str, ...] | list[str]) -> dict[str, str]:

        if not codes:
            return {}

        statement = select(Role.code, Role.name).where(Role.code.in_(list(codes)))

        rows = await self.db.execute(statement)

        return {code: name for code, name in rows.all()}

    async def get_permission_names(
        self, codes: tuple[str, ...] | list[str]
    ) -> dict[str, str]:

        if not codes:
            return {}

        statement = select(Permission.code, Permission.name).where(
            Permission.code.in_(list(codes))
        )

        rows = await self.db.execute(statement)

        return {code: name for code, name in rows.all()}
