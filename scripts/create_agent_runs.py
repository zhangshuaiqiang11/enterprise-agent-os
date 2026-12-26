"""建 agent_runs 表（管理员）并验证幂等创建（应用账号）。"""

import asyncio
import os
import uuid

from dotenv import load_dotenv
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.models import AgentRun
from packages.database.session import Base, SessionLocal, build_database_url

load_dotenv()


async def main() -> None:
    # 1. 管理员连接建表 + 给应用账号授权（只给数据读写，不给 DDL）
    admin_engine = create_async_engine(build_database_url(admin=True))
    async with admin_engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn, tables=[AgentRun.__table__], checkfirst=True
            )
        )
        app_user = os.environ["PLATFORM_DB_USER"]
        await conn.execute(
            text(
                f"GRANT SELECT, INSERT, UPDATE, DELETE "
                f'ON iam.agent_runs TO "{app_user}"'
            )
        )
    await admin_engine.dispose()
    print("agent_runs 表已就绪，应用账号已授权")

    # 2. 应用账号幂等创建
    run_id = str(uuid.uuid4())
    async with SessionLocal() as session:
        stmt = (
            pg_insert(AgentRun)
            .values(
                id=run_id,
                tenant_id="demo-tenant",
                agent_id="echo-agent",
                idempotency_key="demo-key-001",
                input_payload={"text": "hello agent os"},
            )
            .on_conflict_do_nothing(constraint="uq_agent_runs_tenant_idempotency")
        )
        await session.execute(stmt)
        await session.commit()

        row = (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.tenant_id == "demo-tenant",
                    AgentRun.idempotency_key == "demo-key-001",
                )
            )
        ).scalar_one()
        print("run:", row.id, row.status, row.agent_id)


if __name__ == "__main__":
    asyncio.run(main())
