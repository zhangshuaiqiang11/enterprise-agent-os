"""Opt-in local PostgreSQL/MCP test. All test records are rolled back."""
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from packages.database.session import engine
from packages.database.models import User, Quote
from packages.governance import connectors, workflows
from packages.governance.platform_models import CapabilityRegistration, WorkflowRun, PlatformEvidence
from packages.services.quote_service import QuoteService
from packages.services.user_service import UserService

pytestmark = [pytest.mark.integration, pytest.mark.fault,
              pytest.mark.skipif(os.getenv("RUN_PLATFORM_DB_TEST") != "1", reason="requires local PostgreSQL and MCP")]


async def test_durable_lease_reclaim_with_real_mcp(monkeypatch):
    assert engine.url.host in {"localhost", "127.0.0.1", "::1"}, "local database required"
    async with engine.connect() as conn:
        outer = await conn.begin()
        maker = async_sessionmaker(bind=conn, expire_on_commit=False, autoflush=False,
                                   join_transaction_mode="create_savepoint")
        try:
            async with maker() as db:
                ids = (await db.scalars(select(User.id).where(User.is_active.is_(True)))).all()
                selected = None
                for uid in ids:
                    user = await UserService(db).get_principal(uid)
                    if not {"agent:invoke", "quote:read"} <= set(user.permissions):
                        continue
                    quotes = (await db.scalars(select(Quote.id).where(
                        Quote.tenant_id == user.tenant_id, Quote.status == "published"))).all()
                    for qid in quotes:
                        if (await QuoteService(db).inspect_tool(user, ("customer-service",), "get_quote",
                                                                qid, "platform-recovery-test"))["allowed"]:
                            selected = user, qid
                            break
                    if selected:
                        break
                if not selected:
                    pytest.skip("no authorized local quote fixture")
                user, qid = selected
                p = connectors.provider_for("builtin-customer-service", user.tenant_id)
                item = next(i for i in await connectors.discover(p, user) if i["name"] == "get_quote")
                rid = uuid4().hex
                digest = connectors.digest(p, item["name"], item["schema"])
                db.add(CapabilityRegistration(id=rid, tenant_id=user.tenant_id, provider="builtin-customer-service",
                    capability="get_quote", kind="mcp", digest=digest, enabled=True,
                    definition={"schema":item["schema"], "description":"test", "owner":user.user_id,
                                "users":[], "roles":[]}))
                await db.flush()
                plan = workflows.Plan(tasks=[workflows.Task(id="n1", capability_id=rid,
                                                             arguments={"quote_id":qid})])
                job = await workflows.enqueue(db, user, plan)
                job_id = job.id
            monkeypatch.setattr(workflows, "SessionLocal", maker)
            first = await workflows.claim()
            assert first[0] == job_id
            from apps.admin_api.routers.platform_governance import run_action
            async with maker() as db:
                assert (await run_action(job_id, "pause", user, db))["status"] == "paused"
                assert (await run_action(job_id, "resume", user, db))["status"] == "queued"
            assert not await workflows.checkpoint(job_id, first[1], {})
            first = await workflows.claim()
            async with maker.begin() as db:
                now = await db.scalar(select(func.now()))
                await db.execute(update(WorkflowRun).where(WorkflowRun.id == job_id)
                                 .values(lease_until=now-timedelta(seconds=1)))
            second = await workflows.claim()
            assert second[0] == job_id and second[1] != first[1]
            assert not await workflows.checkpoint(job_id, first[1], {})
            await workflows.process(second)
            async with maker() as db:
                row = await workflows.owned(db, user, job_id)
                assert row.status == "completed"
                assert row.checkpoints["n1"]["status"] == "completed"
            async with maker() as db:
                failed_job = await workflows.enqueue(db, user, plan)
                failed_id = failed_job.id
            lease = await workflows.claim()
            assert lease[0] == failed_id
            assert await workflows.checkpoint(failed_id, lease[1], {"n1":{"status":"failed"}}, "failed")
            async with maker() as db:
                evidence = (await db.scalars(select(PlatformEvidence).where(
                    PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "regression"))).all()
                assert any(e.data.get("source") == failed_id and e.data["fixture"] is None for e in evidence)
            async with maker() as db:
                cancelled = await workflows.enqueue(db, user, plan)
                cancelled_id = cancelled.id
                assert (await run_action(cancelled_id, "cancel", user, db))["status"] == "cancelled"
                replacement = await run_action(cancelled_id, "rerun", user, db)
                assert replacement["id"] != cancelled_id and replacement["status"] == "queued"
                assert (await run_action(cancelled_id, "rerun", user, db))["id"] == replacement["id"]
                original = await workflows.owned(db, user, cancelled_id)
                assert original.status == "cancelled"
                new = await workflows.owned(db, user, replacement["id"])
                assert new.checkpoints == {} and new.plan["source_run_id"] == cancelled_id
            third = await workflows.claim()
            assert third[0] == replacement["id"]
            await workflows.process(third)
            async with maker() as db:
                assert (await workflows.owned(db, user, third[0])).status == "completed"
        finally:
            await outer.rollback()
