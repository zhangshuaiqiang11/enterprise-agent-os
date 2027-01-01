import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from packages.database.session import engine
from packages.database.models import User
from packages.governance import custom_skills
from packages.services.user_service import UserService
from apps.admin_api.routers.platform_governance import SkillBody, create_skill, update_skill, disable_skill

pytestmark = [pytest.mark.integration, pytest.mark.skipif(os.getenv("RUN_PLATFORM_DB_TEST") != "1",
                                                       reason="requires local PostgreSQL")]


async def test_skill_crud_and_pins_rollback():
    assert engine.url.host in {"localhost", "127.0.0.1", "::1"}
    async with engine.connect() as conn:
        outer = await conn.begin()
        maker = async_sessionmaker(bind=conn, expire_on_commit=False, autoflush=False,
                                   join_transaction_mode="create_savepoint")
        try:
            async with maker() as db:
                ids = (await db.scalars(select(User.id).where(User.is_active.is_(True)))).all()
                user = None
                for uid in ids:
                    principal = await UserService(db).get_principal(uid)
                    if {"iam:manage", "agent:invoke"} <= set(principal.permissions):
                        user = principal
                        break
                if not user:
                    pytest.skip("no local administrator")
                request = SimpleNamespace(state=SimpleNamespace(request_id=uuid4().hex))
                body = SkillBody(name="测试技能", instructions="简洁回答")
                created = await create_skill(body, request, user, db)
                row = await custom_skills.get(db, user, created["id"])
                old = custom_skills.digest(row)
                changed = await update_skill(row.id, SkillBody(name="测试技能", instructions="分点回答",
                    revision=1), request, user, db)
                assert changed["revision"] == 2
                with pytest.raises(HTTPException) as error:
                    await custom_skills.get(db, user, row.id, old)
                assert error.value.status_code == 409
                await disable_skill(row.id, request, user, db)
                with pytest.raises(HTTPException):
                    await custom_skills.get(db, user, row.id)
        finally:
            await outer.rollback()
