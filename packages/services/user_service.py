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


class Principal(BaseModel):

    model_config = ConfigDict(frozen=True)

    user_id: str

    username: str

    tenant_id: str

    roles: tuple[str, ...]

    permissions: tuple[str, ...]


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
        )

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
