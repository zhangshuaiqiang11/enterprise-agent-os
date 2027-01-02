import asyncio

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.models import (
    Permission,
    Role,
    RolePermission,
)
from packages.database.session import build_database_url
from packages.knowledge.permissions import KNOWLEDGE_PERMISSIONS

FILE_PERMISSIONS = [
    *KNOWLEDGE_PERMISSIONS,
    {"code": "file:read", "name": "读取文件与下载版本"},
    {"code": "file:write", "name": "上传新文件与新版本"},
    {"code": "file:bind", "name": "将文件绑定到任务"},
    {"code": "file:sandbox", "name": "将绑定文件送入沙箱"},
    {"code": "file:manage", "name": "管理租户内文件资产"},
    {"code": "sandbox:read", "name": "查看沙箱列表与状态"},
    {"code": "sandbox:inspect", "name": "查看沙箱文件、日志与指标"},
    {"code": "sandbox:create", "name": "创建调试沙箱"},
    {"code": "sandbox:operate", "name": "暂停、恢复、续期或停止沙箱"},
    {"code": "sandbox:destroy", "name": "销毁沙箱"},
    {"code": "sandbox:grant", "name": "按人授予沙箱权限"},
    {"code": "sandbox:admin", "name": "管理本租户全部沙箱与回收策略"},
    {"code": "sandbox:secret", "name": "注入或轮换沙箱凭据元数据"},
    {"code": "sandbox:execute", "name": "在授权链路中执行沙箱任务"},
]

ROLE_GRANTS = [
    *[{"role_code": role, "permission_code": item["code"]}
      for role in ("advisor", "file_admin") for item in KNOWLEDGE_PERMISSIONS],
    {"role_code": "lab_reviewer", "permission_code": "knowledge:read"},
    # 客服人员遵循最小权限原则，仅保留只读（方便后续做越权对比测试）
    {"role_code": "customer_service", "permission_code": "file:read"},
    # 顾问拥有文件上传、读取、绑定与沙箱核对完整链路权限
    {"role_code": "advisor", "permission_code": "agent:invoke"},
    {"role_code": "advisor", "permission_code": "file:read"},
    {"role_code": "advisor", "permission_code": "file:write"},
    {"role_code": "advisor", "permission_code": "file:bind"},
    {"role_code": "advisor", "permission_code": "file:sandbox"},
    {"role_code": "advisor", "permission_code": "sandbox:read"},
    {"role_code": "advisor", "permission_code": "sandbox:inspect"},
    {"role_code": "advisor", "permission_code": "sandbox:create"},
    {"role_code": "advisor", "permission_code": "sandbox:operate"},
    {"role_code": "advisor", "permission_code": "sandbox:destroy"},
    {"role_code": "advisor", "permission_code": "sandbox:grant"},
    {"role_code": "advisor", "permission_code": "sandbox:secret"},
    {"role_code": "advisor", "permission_code": "sandbox:execute"},
    {"role_code": "lab_reviewer", "permission_code": "agent:invoke"},
    {"role_code": "lab_reviewer", "permission_code": "file:read"},
    # 租户文件管理员角色（可跨 owner 管理同租户文件）
    {"role_code": "file_admin", "permission_code": "agent:invoke"},
    {"role_code": "file_admin", "permission_code": "file:read"},
    {"role_code": "file_admin", "permission_code": "file:write"},
    {"role_code": "file_admin", "permission_code": "file:bind"},
    {"role_code": "file_admin", "permission_code": "file:sandbox"},
    {"role_code": "file_admin", "permission_code": "file:manage"},
    {"role_code": "file_admin", "permission_code": "sandbox:read"},
    {"role_code": "file_admin", "permission_code": "sandbox:inspect"},
    {"role_code": "file_admin", "permission_code": "sandbox:operate"},
    {"role_code": "file_admin", "permission_code": "sandbox:destroy"},
    {"role_code": "file_admin", "permission_code": "sandbox:execute"},
]


async def main():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)

    async def seed(conn, model, rows):
        statement = insert(model).values(rows).on_conflict_do_nothing()
        await conn.execute(statement)

    try:
        async with engine.begin() as conn:
            await seed(
                conn,
                Role,
                [{"code": "file_admin", "name": "文件资产管理员"}],
            )
            await seed(conn, Permission, FILE_PERMISSIONS)
            await seed(conn, RolePermission, ROLE_GRANTS)

        print("File permissions initialized successfully.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
