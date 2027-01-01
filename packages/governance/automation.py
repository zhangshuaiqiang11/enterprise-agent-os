"""Opt-in scheduled replay of reviewed, read-only regression cases."""
import asyncio
import hashlib
import logging
import os
import time
from uuid import uuid4
from sqlalchemy import select, text
from packages.database.session import SessionLocal
from packages.governance.platform_models import PlatformEvidence, WorkflowRun
from packages.services.user_service import UserService


def settings():
    try:
        interval = max(300, int(os.getenv("AGENT_AUTO_GOVERNANCE_INTERVAL", "3600")))
        limit = max(1, min(10, int(os.getenv("AGENT_AUTO_GOVERNANCE_LIMIT", "3"))))
    except ValueError:
        interval, limit = 3600, 3
    return os.getenv("AGENT_AUTO_GOVERNANCE", "false").lower() == "true", interval, limit


async def claim_cases(tenant, interval, limit, *, case_ids=None):
    """Claim a bounded batch once per case and time window across workers."""
    bucket = int(time.time()) // interval
    lock = int.from_bytes(hashlib.sha256(("automation:" + tenant).encode()).digest()[:8], "big", signed=True)
    async with SessionLocal.begin() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
        rows = (await db.scalars(select(PlatformEvidence).where(
            PlatformEvidence.tenant_id == tenant, PlatformEvidence.kind.in_(["regression", "auto_attempt"]))
            .order_by(PlatformEvidence.created_at.desc()))).all()
        if case_ids is not None:
            rows = [r for r in rows if r.id in case_ids or r.data.get("case_id") in case_ids]
        attempts = {r.fingerprint for r in rows if r.kind == "auto_attempt"}
        used = sum(r.data.get("bucket") == bucket and r.data.get("interval") == interval
                   for r in rows if r.kind == "auto_attempt")
        if used >= limit:
            return []
        last = {}
        for r in rows:
            if r.kind == "auto_attempt":
                last.setdefault(r.data.get("case_id"), r.created_at)
        cases = [r for r in rows if r.kind == "regression" and r.data.get("state") == "approved"
                 and r.data.get("fixture") and r.data.get("target_kind") in {"model", "version"}
                 and r.data.get("reviewer")]
        cases.sort(key=lambda r: (r.id in last, last.get(r.id) or r.created_at))
        claimed = []
        for row in cases:
            fingerprint = hashlib.sha256(f"{row.id}:{bucket}:{interval}".encode()).hexdigest()
            if fingerprint in attempts:
                continue
            attempt = PlatformEvidence(id=uuid4().hex, tenant_id=tenant, kind="auto_attempt",
                fingerprint=fingerprint, data={"case_id":row.id, "state":"started",
                                               "reviewer":row.data["reviewer"], "bucket":bucket,
                                               "interval":interval})
            db.add(attempt)
            claimed.append((attempt.id, row.id, row.data["reviewer"]))
            if len(claimed) >= limit - used:
                break
        return claimed


async def replay_tenant(tenant, interval, limit):
    from apps.admin_api.routers.platform_governance import run_case
    from packages.services.catalog_management import admin
    for attempt_id, case_id, reviewer in await claim_cases(tenant, interval, limit):
        outcome = {"state":"error"}
        try:
            async with asyncio.timeout(120):
                async with SessionLocal() as db:
                    user = await UserService(db).get_principal(reviewer)
                    if user.tenant_id != tenant:
                        raise PermissionError()
                    admin(user)
                    result = await run_case(case_id, user=user, db=db)
                    outcome = {"state":"passed" if result.get("passed") else "failed",
                               "evidence_id":result.get("id")}
        except Exception as exc:
            outcome = {"state":"error", "error_type":type(exc).__name__}
        async with SessionLocal.begin() as db:
            row = await db.get(PlatformEvidence, attempt_id)
            if row:
                row.data = {**row.data, **outcome}


async def reconcile_workflow_regressions(tenant=None, *, evidence_ids=None):
    """Settle queued regression evidence when its durable workflow finishes."""
    async with SessionLocal.begin() as db:
        query = select(PlatformEvidence).where(
            PlatformEvidence.kind == "regression_run",
            PlatformEvidence.data["status"].as_string() == "queued")
        if tenant is not None:
            query = query.where(PlatformEvidence.tenant_id == tenant)
        if evidence_ids is not None:
            query = query.where(PlatformEvidence.id.in_(evidence_ids))
        rows = (await db.scalars(query.with_for_update(skip_locked=True).limit(100))).all()
        for row in rows:
            run = await db.scalar(select(WorkflowRun).where(
                WorkflowRun.id == row.data.get("run_id"), WorkflowRun.tenant_id == row.tenant_id))
            if run and run.status in {"completed", "failed", "cancelled"}:
                row.data = {**row.data, "status":run.status, "passed":run.status == "completed"}


async def run_automation():
    while True:
        enabled, interval, limit = settings()
        try:
            await reconcile_workflow_regressions()
            if enabled:
                async with SessionLocal() as db:
                    tenants = (await db.scalars(select(PlatformEvidence.tenant_id).where(
                        PlatformEvidence.kind == "regression").distinct())).all()
                for tenant in tenants:
                    await replay_tenant(tenant, interval, limit)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.getLogger(__name__).warning("automation error type=%s", type(exc).__name__)
        await asyncio.sleep(min(interval, 60))
