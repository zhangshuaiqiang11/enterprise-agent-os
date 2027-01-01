"""Restore the original demo adapter catalog after a fresh local DB recovery.
Existing records and tenant links are never overwritten or re-enabled.
"""
import asyncio
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine
from packages.database.models import Agent, Tenant, TenantAgent
from packages.database.session import build_database_url

BUILTINS = [
    (dict(id="secure-review", name="安全审批助手", description="Aegra 审批与人工确认",
          protocol="aegra", binding="aegra-secure-review", capability="review",
          version="1.0", enabled=True, canary_percent=0), ("shenzhen","shanghai")),
    (dict(id="patent-planner", name="专利检索规划", description="HTTP 专利检索策略规划",
          protocol="http", binding="http-patent-planner", capability="patent",
          version="1.0", enabled=True, canary_percent=0), ("shenzhen",)),
]


async def main():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    try:
        async with engine.begin() as db:
            tenants = set((await db.scalars(select(Tenant.id))).all())
            for row, scope in BUILTINS:
                created = await db.scalar(insert(Agent).values(**row).on_conflict_do_nothing().returning(Agent.id))
                if not created:
                    continue
                for tenant in scope:
                    if tenant in tenants:
                        await db.execute(insert(TenantAgent).values(tenant_id=tenant,agent_id=created,enabled=True)
                                         .on_conflict_do_nothing())
                print("Restored demo adapter:",created)
    finally:
        await engine.dispose()


if __name__=="__main__":
    asyncio.run(main())
