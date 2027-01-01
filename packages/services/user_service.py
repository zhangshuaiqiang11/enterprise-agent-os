from uuid import uuid4

from fastapi import HTTPException

from pwdlib import PasswordHash

from pydantic import BaseModel, ConfigDict

from sqlalchemy.ext.asyncio import AsyncSession

from starlette.concurrency import run_in_threadpool

from packages.database.models import User

from packages.repositories.user_repository import UserRepository

password_hash = PasswordHash.recommended()

DUMMY_HASH = password_hash.hash(str(uuid4()))

# 登录名容易和租户、角色撞名，界面展示用中文账号名。
ACCOUNT_DISPLAY_NAMES = {
    "advisor": "深圳顾问",
    "customer": "深圳客服",
    "shanghai": "上海顾问",
    "reviewer": "深圳审批人",
}


class Principal(BaseModel):

    model_config = ConfigDict(frozen=True)

    user_id: str

    username: str

    tenant_id: str

    roles: tuple[str, ...]

    permissions: tuple[str, ...]
    knowledge_clearance: int = 1


class UserService:

    def __init__(self, db: AsyncSession):

        self.repository = UserRepository(db)

    async def build_principal(self, user: User) -> Principal:

        roles = await self.repository.get_roles(user.id)

        permissions = await self.repository.get_permissions(user.id)

        return Principal(
            user_id=user.id,
            username=user.username,
            tenant_id=user.tenant_id,
            roles=tuple(roles),
            permissions=tuple(permissions),
            knowledge_clearance=getattr(user, "knowledge_clearance", 1),
        )

    async def build_profile(self, principal: Principal) -> dict:

        tenant = await self.repository.get_tenant(principal.tenant_id)

        role_names = await self.repository.get_role_names(principal.roles)

        permission_names = await self.repository.get_permission_names(
            principal.permissions
        )

        return {
            "user_id": principal.user_id,
            "username": principal.username,
            "display_name": ACCOUNT_DISPLAY_NAMES.get(
                principal.username, principal.username
            ),
            "tenant_id": principal.tenant_id,
            "tenant_name": tenant.name if tenant else principal.tenant_id,
            "roles": list(principal.roles),
            "permissions": list(principal.permissions),
            "role_items": [
                {"code": code, "name": role_names.get(code) or code}
                for code in principal.roles
            ],
            "permission_items": [
                {"code": code, "name": permission_names.get(code) or code}
                for code in principal.permissions
            ],
        }

    async def authenticate(self, username: str, password: str) -> Principal:

        user = await self.repository.get_by_username(username)

        stored_hash = user.password_hash if user else DUMMY_HASH

        valid = await run_in_threadpool(password_hash.verify, password, stored_hash)

        if not user or not valid:

            raise HTTPException(status_code=401, detail="用户名或密码错误")

        return await self.build_principal(user)

    async def get_principal(self, user_id: str) -> Principal:

        user = await self.repository.get_by_id(user_id)

        if not user:

            raise HTTPException(
                status_code=401,
                detail="账号不可用或已被禁用",
                headers={"WWW-Authenticate": "Bearer"},
            )

        return await self.build_principal(user)
