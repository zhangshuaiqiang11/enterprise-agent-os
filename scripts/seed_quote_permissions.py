import asyncio

from sqlalchemy.dialects.postgresql import insert

from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.session import build_database_url

from packages.database.models import (
    Role,
    Permission,
    UserRole,
    RolePermission,
    Quote,
    QuoteGrant,
)


async def main():

    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)

    async def seed(conn, model, rows):

        statement = insert(model).values(rows).on_conflict_do_nothing()

        await conn.execute(statement)

    try:

        async with engine.begin() as conn:

            # 1. 创建内部成本查看角色
            await seed(conn, Role, [{"code": "cost_viewer", "name": "内部成本查看员"}])

            # 2. 创建报价相关权限
            await seed(
                conn,
                Permission,
                [
                    {"code": "quote:read", "name": "读取公开报价"},
                    {"code": "quote:cost", "name": "读取内部成本"},
                ],
            )

            # 3. 分配角色权限
            await seed(
                conn,
                RolePermission,
                [
                    {"role_code": "customer_service", "permission_code": "quote:read"},
                    {"role_code": "advisor", "permission_code": "quote:read"},
                    {"role_code": "lab_reviewer", "permission_code": "quote:read"},
                    {"role_code": "cost_viewer", "permission_code": "quote:cost"},
                ],
            )

            # 4. 深圳顾问额外拥有成本查看角色
            await seed(
                conn, UserRole, [{"user_id": "user-002", "role_code": "cost_viewer"}]
            )

            # 5. 初始化报价资源
            await seed(
                conn,
                Quote,
                [
                    {
                        "id": "quote-001",
                        "tenant_id": "shenzhen",
                        "title": "发明专利申请",
                        "price_cents": 500000,
                        "cost_cents": 200000,
                        "status": "published",
                    },
                    {
                        "id": "quote-002",
                        "tenant_id": "shenzhen",
                        "title": "海外专利申请",
                        "price_cents": 800000,
                        "cost_cents": 350000,
                        "status": "published",
                    },
                    {
                        "id": "quote-003",
                        "tenant_id": "shanghai",
                        "title": "上海专利申请",
                        "price_cents": 600000,
                        "cost_cents": 250000,
                        "status": "published",
                    },
                    {
                        "id": "quote-004",
                        "tenant_id": "shenzhen",
                        "title": "已归档专利报价",
                        "price_cents": 300000,
                        "cost_cents": 120000,
                        "status": "archived",
                    },
                ],
            )

            # 6. 初始化资源授权名单
            await seed(
                conn,
                QuoteGrant,
                [
                    {
                        "quote_id": "quote-001",
                        "user_id": "user-001",
                        "action": "quote:read",
                    },
                    {
                        "quote_id": "quote-001",
                        "user_id": "user-002",
                        "action": "quote:read",
                    },
                    {
                        "quote_id": "quote-001",
                        "user_id": "user-004",
                        "action": "quote:read",
                    },
                    {
                        "quote_id": "quote-002",
                        "user_id": "user-004",
                        "action": "quote:read",
                    },
                    {
                        "quote_id": "quote-001",
                        "user_id": "user-002",
                        "action": "quote:cost",
                    },
                    {
                        "quote_id": "quote-002",
                        "user_id": "user-002",
                        "action": "quote:read",
                    },
                    {
                        "quote_id": "quote-003",
                        "user_id": "user-003",
                        "action": "quote:read",
                    },
                    {
                        "quote_id": "quote-004",
                        "user_id": "user-001",
                        "action": "quote:read",
                    },
                ],
            )

        print("Quote permissions initialized.")

    finally:

        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
