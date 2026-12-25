import asyncio
import logging

from fastapi import HTTPException
from sqlalchemy import select

from packages.database.models import StudioRun
from packages.database.session import SessionLocal, engine
from packages.queue.celery_app import celery_app
from packages.queue.publisher import TASK_NAME
from packages.queue.state import claim_queued_job, record_job_event
from packages.sandbox.opensandbox_runtime import (
    CleanupFailed,
    CommandTimedOut,
    SandboxCreateTimedOut,
    run_attachment_audit,
)
from packages.services.file_service import (
    DEFAULT_SANDBOX_CHAIN,
    FileService,
    FileServiceError,
)
from packages.services.user_service import UserService
from packages.storage.object_store import get_object_store

logger = logging.getLogger(__name__)


async def _record(run_id: str, task_id: str, kind: str, status: str, *, report=None, **changes) -> bool:
    """Only the live attempt may update an existing, non-deleted run."""
    async with SessionLocal.begin() as db:
        run = await db.scalar(select(StudioRun).where(StudioRun.id == run_id).with_for_update())
        if not run or run.doc.get("deleted") is True:
            return False
        state = run.doc.get("state") or {}
        if state.get("task_id") != task_id or state.get("job_status") != "running":
            return False
        if report is not None:
            doc = dict(run.doc)
            doc["audit_report"] = report
            run.doc = doc
        record_job_event(run, kind=kind, status=status, **changes)
        return True


async def _run_audit(run_id: str, task_id: str) -> dict:
    async with SessionLocal.begin() as db:
        run = await db.scalar(select(StudioRun).where(StudioRun.id == run_id).with_for_update())
        if run is None or not claim_queued_job(run.doc, task_id):
            return {"run_id": run_id, "status": "ignored"}
        tenant_id, owner_id = run.tenant, run.owner
        frozen_bindings = (run.doc.get("state") or {}).get("job_bindings")
        record_job_event(run, kind="job.started", status="running")

    try:
        async with SessionLocal() as db:
            principal = await UserService(db).get_principal(owner_id)
            if principal.tenant_id != tenant_id:
                await _record(run_id, task_id, "job.authorization.denied", "denied", error_code="TENANT_MISMATCH")
                return {"run_id": run_id, "status": "denied"}

        async with SessionLocal() as db:
            attachments = await FileService(db, get_object_store()).load_bound_attachments_for_sandbox(
                user=principal,
                run_id=run_id,
                agent_chain=DEFAULT_SANDBOX_CHAIN,
            )
        current_bindings = sorted(
            [{"file_id": a.file_id, "version": a.version, "sha256": a.sha256} for a in attachments],
            key=lambda b: b["file_id"],
        )
        if not frozen_bindings or current_bindings != frozen_bindings:
            await _record(run_id, task_id, "job.failed", "failed", error_code="BINDINGS_CHANGED")
            return {"run_id": run_id, "status": "failed", "error_code": "BINDINGS_CHANGED"}

        # Deletion before this checkpoint prevents creating the sandbox. This does
        # not cancel an already-running sandbox; cancellation is a later feature.
        if not await _record(run_id, task_id, "file.reauth.passed", "running", file_count=len(attachments)):
            return {"run_id": run_id, "status": "ignored"}

        async def emit(kind: str, **fields):
            await _record(run_id, task_id, kind, "running", **fields)

        report = await run_attachment_audit(attachments=attachments, run_id=run_id, emit=emit)
    except FileServiceError as exc:
        denied = exc.status_code in (401, 403, 404)
        status = "denied" if denied else "failed"
        await _record(run_id, task_id, "job.authorization.denied" if denied else "job.failed", status, error_code=exc.code)
        return {"run_id": run_id, "status": status, "error_code": exc.code}
    except HTTPException:
        await _record(run_id, task_id, "job.identity.unavailable", "denied", error_code="IDENTITY_UNAVAILABLE")
        return {"run_id": run_id, "status": "denied", "error_code": "IDENTITY_UNAVAILABLE"}
    except SandboxCreateTimedOut:
        # The remote create may have succeeded despite the local timeout. Block
        # resubmission until Day 06's orphan detection can reconcile it.
        await _record(run_id, task_id, "job.partial", "partial", error_code="SANDBOX_CREATE_TIMEOUT")
        return {"run_id": run_id, "status": "partial", "error_code": "SANDBOX_CREATE_TIMEOUT"}
    except CommandTimedOut:
        await _record(run_id, task_id, "job.failed", "failed", error_code="COMMAND_TIMEOUT")
        return {"run_id": run_id, "status": "failed", "error_code": "COMMAND_TIMEOUT"}
    except CleanupFailed:
        await _record(run_id, task_id, "job.partial", "partial", error_code="CLEANUP_FAILED")
        return {"run_id": run_id, "status": "partial", "error_code": "CLEANUP_FAILED"}
    except Exception as exc:
        logger.exception("sandbox_audit_worker_failed run_id=%s", run_id)
        await _record(run_id, task_id, "job.failed", "failed", error_code="SANDBOX_ERROR", error_type=type(exc).__name__)
        return {"run_id": run_id, "status": "failed", "error_code": "SANDBOX_ERROR"}

    summary = {
        "file_count": report["file_count"],
        "total_shots": report["total_shots"],
        "all_verified": report["all_verified"],
    }
    await _record(run_id, task_id, "job.completed", "completed", report=report, **summary)
    return {"run_id": run_id, "status": "completed", **summary}


@celery_app.task(name=TASK_NAME, bind=True)
def audit_bound_sandbox_files(self, run_id: str) -> dict:
    async def execute_and_release_connections():
        try:
            return await _run_audit(run_id, self.request.id)
        finally:
            # A new asyncio loop is created for each task; pooled connections
            # must not be reused from an earlier, closed loop.
            await engine.dispose()

    return asyncio.run(execute_and_release_connections())
