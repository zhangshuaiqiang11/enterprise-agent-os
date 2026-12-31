import asyncio

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.models import (
    Agent,
    DepartmentCaseGrant,
    Permission,
    RolePermission,
    TenantAgent,
)
from packages.database.session import build_database_url
from packages.department_agents.cases import CASES
from packages.department_agents.catalog import DEPARTMENT_AGENTS

# 同一事业部里，角色有 dept:run 也不等于能办每一张单。
ADVISOR_DENIED_CASES = {("fin-expense-batch", "EXP-2026-001")}
REVIEWER_ALLOWED_CASES = {
    ("fin-expense-batch", "EXP-2026-001"),
    ("fin-expense-batch", "EXP-2026-002"),
}


async def main():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)

    agents = [
        {
            "id": spec["id"],
            "name": spec["name"],
            "description": spec["description"],
            "protocol": "local",
            "capability": spec["capability"],
            "binding": "local-department-v1",
            "version": "1.0.0",
            "enabled": True,
        }
        for spec in DEPARTMENT_AGENTS.values()
    ]
    tenant_rows = [
        {"tenant_id": "shenzhen", "agent_id": spec["id"], "enabled": True}
        for spec in DEPARTMENT_AGENTS.values()
    ]

    try:
        async with engine.begin() as conn:
            permission = insert(Permission).values(
                {"code": "dept:run", "name": "运行部门作业助手"}
            )
            await conn.execute(
                permission.on_conflict_do_nothing(index_elements=["code"])
            )

            for role_code in ("advisor", "lab_reviewer"):
                grant = insert(RolePermission).values(
                    {"role_code": role_code, "permission_code": "dept:run"}
                )
                await conn.execute(
                    grant.on_conflict_do_nothing(
                        index_elements=["role_code", "permission_code"]
                    )
                )

            agent_stmt = insert(Agent).values(agents)
            await conn.execute(
                agent_stmt.on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "name": agent_stmt.excluded.name,
                        "description": agent_stmt.excluded.description,
                        "protocol": agent_stmt.excluded.protocol,
                        "capability": agent_stmt.excluded.capability,
                        "binding": agent_stmt.excluded.binding,
                        "version": agent_stmt.excluded.version,
                        "enabled": agent_stmt.excluded.enabled,
                    },
                )
            )

            tenant_stmt = insert(TenantAgent).values(tenant_rows)
            await conn.execute(
                tenant_stmt.on_conflict_do_update(
                    index_elements=["tenant_id", "agent_id"],
                    set_={"enabled": tenant_stmt.excluded.enabled},
                )
            )

            grant_rows = []
            for row in CASES.values():
                key = (row["agent_id"], row["case_id"])
                if key not in ADVISOR_DENIED_CASES:
                    grant_rows.append(
                        {
                            "tenant_id": row["tenant_id"],
                            "agent_id": row["agent_id"],
                            "case_id": row["case_id"],
                            "user_id": "user-002",
                            "action": "dept:run",
                        }
                    )
                if key in REVIEWER_ALLOWED_CASES:
                    grant_rows.append(
                        {
                            "tenant_id": row["tenant_id"],
                            "agent_id": row["agent_id"],
                            "case_id": row["case_id"],
                            "user_id": "user-004",
                            "action": "dept:run",
                        }
                    )
            if grant_rows:
                grant_stmt = insert(DepartmentCaseGrant).values(grant_rows)
                await conn.execute(grant_stmt.on_conflict_do_nothing())

        print(f"Department agents registered: {len(agents)}")
        print(f"Department case grants registered: {len(grant_rows)}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
