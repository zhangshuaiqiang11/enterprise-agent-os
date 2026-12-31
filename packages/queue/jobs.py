"""审计尝试由 PostgreSQL 持有。每次状态变更都先锁定 run，再锁定其 attempt。"""
from datetime import datetime, timedelta
import hashlib
from packages.queue.celery_app import NAMESPACE, QUEUE_NAME
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select

from packages.database.models import AuditAttempt, StudioRun
from packages.queue.state import record_job_event

MAX_ATTEMPTS = 3
LEASE_SECONDS = 30
POLL_SECONDS = 1
RECHECK_SECONDS = 5
ACTIVE = {"queued", "running", "cancelling", "recovering"}
RETRYABLE = {"failed", "denied", "cancelled"}
TRANSIENT = {"WORKER_LOST", "SANDBOX_CREATE_TIMEOUT", "COMMAND_TIMEOUT", "TRANSPORT_ERROR", "QUOTE_SQL_TIMEOUT"}


async def db_time(db) -> datetime:
    return await db.scalar(select(func.clock_timestamp()))


def key_digest(user, key: str | None) -> str | None:
    if key is None:
        return None  # 兼容旧客户端时，仍按 run 级做重复提交保护。
    if not key.strip():
        raise HTTPException(422, "幂等键不能为空")
    scope = (NAMESPACE, user.tenant_id, user.user_id, key)
    return hashlib.sha256("\0".join(scope).encode()).hexdigest()


async def current_attempt(db, run):
    task_id = run.doc.get("state", {}).get("task_id")
    if not task_id:
        return None
    return await db.scalar(select(AuditAttempt).where(
        AuditAttempt.id == task_id, AuditAttempt.run_id == run.id,
        AuditAttempt.namespace == NAMESPACE,
    ).with_for_update())


async def lock_attempt(db, run_id: str, task_id: str):
    run = await db.scalar(select(StudioRun).where(StudioRun.id == run_id).with_for_update())
    if not run or run.doc.get("state", {}).get("task_id") != task_id:
        return None, None
    return run, await current_attempt(db, run)


def transition(run, job, status, kind, *, actor="celery-worker", error=None, **details):
    job.status, job.error = status, error
    if status not in ACTIVE:
        job.lease_until = job.wake_at = None
    if run.doc.get("deleted"):
        # 已隐藏的 run 继续保持隐藏；只更新本次尝试的清理台账。
        return
    record_job_event(
        run, kind=kind, status=status, actor=actor, job_status=status,
        task_id=job.id, attempt=job.number, error_code=error, **details,
    )


def enqueue(db, run, bindings, now, *, actor, number=1, retry_of=None,
            request_key=None, delay=0):
    available = now + timedelta(seconds=delay)
    job = AuditAttempt(
        id=uuid4().hex, run_id=run.id, namespace=NAMESPACE, request_key=request_key,
        number=number, retry_of=retry_of, status="queued", bindings=bindings,
        available_at=available, wake_at=available, sandbox_phase="none",
    )
    db.add(job)
    doc = dict(run.doc)
    state = dict(doc.get("state") or {})
    for field in ("error_code", "error_type", "file_count", "total_shots", "all_verified",
                  "sandbox_id", "total_bytes", "timeout_seconds", "job_bindings", "state", "observation"):
        state.pop(field, None)
    doc["state"] = state
    doc.pop("audit_report", None)
    run.doc = doc
    transition(run, job, "queued", "job.retry.queued" if retry_of else "job.queued",
               actor=actor, file_count=len(bindings), queue=QUEUE_NAME,
               retry_of=retry_of, available_at=available.isoformat())
    return job


def cancel(run, job, actor, now):
    if job.status in ("cancelled", "cancelling"):
        return
    if job.status not in ACTIVE:
        raise HTTPException(409, "这次执行已结束，无法取消")
    if job.status == "queued":
        transition(run, job, "cancelled", "job.cancelled", actor=actor)
    else:
        job.wake_at = now
        transition(run, job, "cancelling", "job.cancel.requested", actor=actor)


def settle(db, run, job, now, *, error=None, denied=False, report=None):
    """仅在销毁成功，或创建从未开始时调用。"""
    if job.status == "cancelling" or run.doc.get("deleted"):
        job.result = None
        transition(run, job, "cancelled", "job.cancelled")
    elif report is not None and error is None and not denied and (
        isinstance(report, dict) and report.get("all_verified") is True
        and type(report.get("file_count")) is int and report["file_count"] > 0
        and type(report.get("total_shots")) is int and report["total_shots"] >= 0
        and (run.doc.get("mode") != "quote-analysis" or isinstance(report.get("quote_analysis"), dict))
    ):
        if run.doc.get("mode") == "quote-analysis":
            job.result = report["quote_analysis"]
            run.doc = {**run.doc, "audit_report": {"all_verified": report["all_verified"], "file_count": 1}}
        else:
            run.doc = {**run.doc, "audit_report": report}
        transition(run, job, "completed", "job.completed",
                   file_count=report["file_count"], total_shots=report["total_shots"],
                   all_verified=report["all_verified"])
    elif denied:
        job.result = None
        transition(run, job, "denied", "job.denied", error=error)
    else:
        error = error or ("SANDBOX_REPORT_INVALID" if report is not None else "MISSING_REPORT")
        job.result = None
        transition(run, job, "failed", "job.failed", error=error,
                   retry_exhausted=error in TRANSIENT and job.number >= MAX_ATTEMPTS)
        if error in TRANSIENT and job.number < MAX_ATTEMPTS:
            enqueue(db, run, job.bindings, now, number=job.number + 1, retry_of=job.id,
                    actor="recovery", delay=2 ** job.number)


def recover(run, job, now, error):
    job.wake_at = now
    job.lease_until = None
    if job.status != "cancelling":
        transition(run, job, "recovering", "job.cleanup.pending", error=error)
