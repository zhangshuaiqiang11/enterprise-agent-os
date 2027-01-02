import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.models import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
)
from packages.database.session import build_database_url
from scripts.seed_file_permissions import FILE_PERMISSIONS, ROLE_GRANTS
from packages.knowledge.permissions import KNOWLEDGE_PERMISSIONS


async def main():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)

    async def seed(conn, model, rows):
        statement = insert(model).values(rows).on_conflict_do_nothing()
        await conn.execute(statement)

    try:
        async with engine.begin() as conn:
            # 1. 补齐文件与 IAM 管理权限码
            await seed(
                conn,
                Permission,
                [
                    *FILE_PERMISSIONS,
                    {"code": "data:manage", "name": "管理租户数据源"},
                    {"code": "iam:manage", "name": "管理租户用户角色与权限"},
                ],
            )

            # 2. 补齐角色
            await seed(
                conn,
                Role,
                [
                    {"code": "file_admin", "name": "文件资产管理员"},
                    {"code": "iam_admin", "name": "租户权限管理员"},
                ],
            )

            # 3. 绑定角色权限
            await seed(
                conn,
                RolePermission,
                [
                    *ROLE_GRANTS,
                    *[{"role_code": "iam_admin", "permission_code": p["code"]} for p in KNOWLEDGE_PERMISSIONS],
                    {"role_code": "iam_admin", "permission_code": "data:manage"},
                    {"role_code": "iam_admin", "permission_code": "iam:manage"},
                    {"role_code": "iam_admin", "permission_code": "agent:invoke"},
                    {"role_code": "iam_admin", "permission_code": "review:read"},
                    {"role_code": "iam_admin", "permission_code": "review:approve"},
                    {"role_code": "iam_admin", "permission_code": "file:read"},
                    {"role_code": "iam_admin", "permission_code": "file:write"},
                    {"role_code": "iam_admin", "permission_code": "file:bind"},
                    {"role_code": "iam_admin", "permission_code": "file:sandbox"},
                    {"role_code": "iam_admin", "permission_code": "file:manage"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:read"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:inspect"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:create"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:operate"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:destroy"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:grant"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:admin"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:secret"},
                    {"role_code": "iam_admin", "permission_code": "sandbox:execute"},
                ],
            )

            # 4. 为深圳/上海演示顾问账号开通 iam_admin（按 username 动态查找 + 兜底 user-002/user-003）
            rows = (
                await conn.execute(
                    select(User.id).where(User.username.in_(["advisor", "shanghai"]))
                )
            ).scalars().all()
            target_ids = sorted(set(rows) | {"user-002", "user-003"})
            # 仅给实际存在的用户绑定，避免外键报错
            existing_ids = set(
                (
                    await conn.execute(select(User.id).where(User.id.in_(target_ids)))
                ).scalars().all()
            )
            if existing_ids:
                await seed(
                    conn,
                    UserRole,
                    [{"user_id": uid, "role_code": "iam_admin"} for uid in sorted(existing_ids)],
                )

        print("IAM admin & file permissions initialized.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
