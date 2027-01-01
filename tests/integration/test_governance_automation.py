"""Isolated PostgreSQL transaction for automation claims and reconciliation."""
import os
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from packages.database.session import engine
from packages.database.models import Tenant
from packages.governance import automation
from packages.governance.platform_models import PlatformEvidence, WorkflowRun

pytestmark = [pytest.mark.integration, pytest.mark.skipif(
    os.getenv("RUN_PLATFORM_DB_TEST") != "1", reason="requires local PostgreSQL")]


async def test_claim_limits_and_workflow_reconciliation(monkeypatch):
    assert engine.url.host in {"localhost", "127.0.0.1", "::1"}
    async with engine.connect() as conn:
        transaction = await conn.begin()
        maker = async_sessionmaker(bind=conn, expire_on_commit=False, autoflush=False,
                                   join_transaction_mode="create_savepoint")
        monkeypatch.setattr(automation, "SessionLocal", maker)
        try:
            async with maker() as db:
                tenant = await db.scalar(select(Tenant.id).limit(1))
            if not tenant:
                pytest.skip("requires an existing local tenant")
            case_ids = set()
            evidence_id = uuid4().hex
            async with maker.begin() as db:
                job_id = uuid4().hex
                db.add(WorkflowRun(id=job_id, tenant_id=tenant, actor="test", status="completed",
                                   plan={"tasks":[]}, checkpoints={}))
                db.add(PlatformEvidence(id=evidence_id, tenant_id=tenant, kind="regression_run",
                    fingerprint=uuid4().hex, data={"run_id":job_id, "status":"queued"}))
                for _ in range(3):
                    case_id = uuid4().hex
                    case_ids.add(case_id)
                    db.add(PlatformEvidence(id=case_id, tenant_id=tenant, kind="regression",
                        fingerprint=uuid4().hex, data={"state":"approved", "fixture":{"text":"test"},
                            "target_kind":"model", "reviewer":"test"}))
            assert len(await automation.claim_cases(tenant, 3600, 2, case_ids=case_ids)) == 2
            assert await automation.claim_cases(tenant, 3600, 2, case_ids=case_ids) == []
            await automation.reconcile_workflow_regressions(tenant, evidence_ids=[evidence_id])
            async with maker() as db:
                row = await db.get(PlatformEvidence, evidence_id)
                assert row.data["passed"] is True
        finally:
            await transaction.rollback()
