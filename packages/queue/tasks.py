import asyncio
from datetime import timedelta
import logging

from botocore.exceptions import ConnectionError as StorageConnectionError
from fastapi import HTTPException
from opensandbox.exceptions import SandboxConnectionException, SandboxTimeoutException

from packages.database.session import SessionLocal, engine
from packages.queue.celery_app import celery_app
from packages.queue.jobs import (
    LEASE_SECONDS, NAMESPACE, POLL_SECONDS, db_time, lock_attempt, recover, settle, transition,
)
from packages.queue.publisher import TASK_NAME
from packages.sandbox.opensandbox_runtime import (
    CleanupFailed, CommandTimedOut, InvalidAuditReport, SandboxCreateTimedOut, run_attachment_audit,
)
from packages.sandbox.reclaim import audit_tags
from packages.services.file_service import FileService, FileServiceError
from packages.services.user_service import UserService
from packages.storage.object_store import get_object_store

logger = logging.getLogger(__name__)


class AttemptStopped(Exception):
    """取消或租约丢失。本次执行不得发布结果。"""


def _live(run, job, now):
    return bool(job and job.status == "running" and not run.doc.get("deleted")
                and job.lease_until and job.lease_until > now)


async def _heartbeat(run_id, task_id):
    while True:
        await asyncio.sleep(POLL_SECONDS)
        async with SessionLocal.begin() as db:
            run, job = await lock_attempt(db, run_id, task_id)
            now = await db_time(db)
            if not _live(run, job, now):
                raise AttemptStopped
            if job.lease_until - now < timedelta(seconds=LEASE_SECONDS * 2 / 3):
                job.lease_until = job.wake_at = now + timedelta(seconds=LEASE_SECONDS)


async def _work(run_id, task_id, tenant, owner, bindings, config=None):
    async def emit(kind, **fields):
        async with SessionLocal.begin() as db:
            run, job = await lock_attempt(db, run_id, task_id)
            now = await db_time(db)
            if not _live(run, job, now):
                # 销毁过程中被取消时，仍可确认清理，但不能发布结果。
                if job and job.status == "cancelling" and fields.get("sandbox_id"):
                    job.sandbox_id = fields["sandbox_id"]
                    job.sandbox_phase = "terminating"
                    job.wake_at = now
                    if kind == "sandbox.destroyed":
                        return
                    # 中止协程前先提交这条清理提示。
                    await db.commit()
                raise AttemptStopped
            if kind == "sandbox.creating":
                job.sandbox_phase = "creating"
                job.watch_until = now + timedelta(seconds=150 + 300 + 30)
            elif kind == "sandbox.allocated":
                job.sandbox_phase = "active"
                job.sandbox_id = fields["sandbox_id"]
            elif kind in {"sandbox.destroyed", "sandbox.cleanup.failed"}:
                job.sandbox_phase = "terminating"
            transition(run, job, "running", kind, **fields)

    async with SessionLocal() as db:
        user = await UserService(db).get_principal(owner)
        if user.tenant_id != tenant:
            raise FileServiceError("TENANT_MISMATCH", "租户已变更", 403)
        attachments = await FileService(db, get_object_store()).load_bound_attachments_for_sandbox(
            user=user, run_id=run_id,
        )
    actual = sorted(
        [{"file_id": a.file_id, "version": a.version, "sha256": a.sha256} for a in attachments],
        key=lambda b: b["file_id"],
    )
    if not bindings or actual != bindings:
        raise FileServiceError("BINDINGS_CHANGED", "附件绑定已变更", 409)
    await emit("file.reauth.passed", file_count=len(attachments))
    if config is not None:
        from packages.quote_analysis.workflow import run
        return await run(user, attachments, config, run_id, emit, audit_tags(NAMESPACE, run_id, task_id))
    return await run_attachment_audit(
        attachments, run_id, emit, tags=audit_tags(NAMESPACE, run_id, task_id),
        defer_cleanup=True, tenant_id=tenant, owner_id=owner,
    )


async def _supervise(*args):
    work = asyncio.create_task(_work(*args))
    heartbeat = asyncio.create_task(_heartbeat(*args[:2]))
    try:
        done, _ = await asyncio.wait({work, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if heartbeat in done:
            await heartbeat
        return await work
    finally:
        # 取消本地协程会执行 SDK 的 destroy/close finally 块。
        for task in (work, heartbeat):
            if not task.done():
                task.cancel()
        await asyncio.gather(work, heartbeat, return_exceptions=True)


async def _run_audit(run_id: str, task_id: str) -> dict:
    async with SessionLocal.begin() as db:
        run, job = await lock_attempt(db, run_id, task_id)
        now = await db_time(db)
        if not job or job.status != "queued" or run.doc.get("deleted") or job.available_at > now:
            return {"status": "ignored"}
        job.lease_until = job.wake_at = now + timedelta(seconds=LEASE_SECONDS)
        transition(run, job, "running", "job.started")
        args = run_id, task_id, run.tenant, run.owner, job.bindings, run.doc.get("analysis_config")

    report, error, denied = None, None, False
    try:
        report = await _supervise(*args)
    except AttemptStopped:
        return {"status": "stopped"}
    except FileServiceError as exc:
        error, denied = exc.code, exc.status_code in (401, 403, 404)
    except HTTPException:
        error, denied = "IDENTITY_UNAVAILABLE", True
    except SandboxCreateTimedOut:
        error = "SANDBOX_CREATE_TIMEOUT"
    except CommandTimedOut:
        error = "COMMAND_TIMEOUT"
    except InvalidAuditReport:
        error = "SANDBOX_REPORT_INVALID"
    except CleanupFailed:
        error = "CLEANUP_FAILED"
    except (SandboxConnectionException, SandboxTimeoutException, StorageConnectionError):
        error = "TRANSPORT_ERROR"
    except Exception as exc:
        logger.error("audit failed task=%s cause=%s", task_id, type(exc).__name__)
        error = "SANDBOX_ERROR"

    async with SessionLocal.begin() as db:
        run, job = await lock_attempt(db, run_id, task_id)
        now = await db_time(db)
        if not _live(run, job, now):
            return {"status": "stopped"}
        if job.sandbox_phase == "terminating":
            # destroy() 只确认请求已发出。实例是否消失由 relay 核验。
            job.result = report
            job.wake_at = now
            job.lease_until = None
            transition(run, job, "recovering", "job.cleanup.verifying", error=error)
            return {"status": "recovering"}
        if job.sandbox_phase in {"creating", "active"}:
            recover(run, job, now, error or "CLEANUP_FAILED")
        else:
            settle(db, run, job, now, error=error, denied=denied, report=report)
        return {"status": job.status, "error_code": error}


@celery_app.task(name=TASK_NAME, bind=True)
def audit_bound_sandbox_files(self, run_id: str) -> dict:
    async def execute():
        try:
            return await _run_audit(run_id, self.request.id)
        finally:
            from packages.data_sources.query_service import reader_engine
            await reader_engine.dispose()
            await engine.dispose()

    return asyncio.run(execute())
