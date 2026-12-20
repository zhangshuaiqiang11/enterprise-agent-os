import os
import asyncio

from pwdlib import PasswordHash

from sqlalchemy.dialects.postgresql import insert

from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.session import build_database_url

from packages.database.models import (
    Tenant,
    User,
    Role,
    Permission,
    UserRole,
    RolePermission,
    ReviewTask,
)

password_hash = PasswordHash.recommended()


async def main():

    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)

    async def seed(conn, model, rows):

        statement = insert(model).values(rows)

        statement = statement.on_conflict_do_nothing(
            index_elements=[column.name for column in model.__table__.primary_key]
        )

        await conn.execute(statement)

    users = [
        {
            "id": "user-001",
            "username": "customer",
            "tenant_id": "shenzhen",
            "password_hash": password_hash.hash(os.environ["LAB_CUSTOMER_PASSWORD"]),
        },
        {
            "id": "user-002",
            "username": "advisor",
            "tenant_id": "shenzhen",
            "password_hash": password_hash.hash(os.environ["LAB_ADVISOR_PASSWORD"]),
        },
        {
            "id": "user-003",
            "username": "shanghai",
            "tenant_id": "shanghai",
            "password_hash": password_hash.hash(os.environ["LAB_SHANGHAI_PASSWORD"]),
        },
    ]

    try:

        async with engine.begin() as conn:

            await seed(
                conn,
                Tenant,
                [
                    {"id": "shenzhen", "name": "深圳事业部"},
                    {"id": "shanghai", "name": "上海事业部"},
                ],
            )

            await seed(conn, User, users)

            await seed(
                conn,
                Role,
                [
                    {"code": "customer_service", "name": "客服人员"},
                    {"code": "advisor", "name": "专利顾问"},
                ],
            )

            await seed(
                conn,
                Permission,
                [
                    {"code": "agent:invoke", "name": "调用Agent"},
                    {"code": "review:read", "name": "查看审批任务"},
                    {"code": "review:approve", "name": "审批任务"},
                ],
            )

            await seed(
                conn,
                UserRole,
                [
                    {"user_id": "user-001", "role_code": "customer_service"},
                    {"user_id": "user-002", "role_code": "advisor"},
                    {"user_id": "user-003", "role_code": "advisor"},
                ],
            )

            await seed(
                conn,
                RolePermission,
                [
                    {
                        "role_code": "customer_service",
                        "permission_code": "agent:invoke",
                    },
                    {"role_code": "advisor", "permission_code": "agent:invoke"},
                    {"role_code": "advisor", "permission_code": "review:read"},
                    {"role_code": "advisor", "permission_code": "review:approve"},
                ],
            )

            await seed(
                conn,
                ReviewTask,
                [
                    {
                        "id": "review-001",
                        "tenant_id": "shenzhen",
                        "title": "深圳客户专利邮件审批",
                    },
                    {
                        "id": "review-002",
                        "tenant_id": "shanghai",
                        "title": "上海客户专利邮件审批",
                    },
                ],
            )

        print("IAM initialization completed.")

    finally:

        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
