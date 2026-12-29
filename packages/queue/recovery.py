"""API 生命周期内的中继。先在短数据库事务中预留到期任务，再做网络 I/O。"""
import asyncio
from datetime import timedelta
import logging

from sqlalchemy import func, select

from packages.database.models import AuditAttempt
from packages.database.session import SessionLocal
from packages.queue.jobs import (
    NAMESPACE, RECHECK_SECONDS, cancel, db_time, lock_attempt, recover, settle,
)
from packages.queue.publisher import publish_sandbox_audit
from packages.sandbox.reclaim import audit_tags, reclaim

log = logging.getLogger(__name__)


async def deliver(run_id, task_id):
    # Broker 是否真正接收可能不确定。每次重发都使用同一个 attempt id。
    sent = False
    try:
        await asyncio.to_thread(publish_sandbox_audit, run_id, task_id=task_id)
        sent = True
    except Exception as exc:
        log.warning("audit dispatch pending task=%s cause=%s", task_id, type(exc).__name__)
    async with SessionLocal.begin() as db:
        _, job = await lock_attempt(db, run_id, task_id)
        if job and job.status == "queued":
            now = await db_time(db)
            if sent:
                job.sent_at = now
            # Worker 可能在提前 ACK 和数据库认领之间退出。
            job.wake_at = now + timedelta(seconds=120 if sent else RECHECK_SECONDS)


async def reconcile(run_id, task_id):
    async with SessionLocal.begin() as db:
        run, job = await lock_attempt(db, run_id, task_id)
        if not job or not job.wake_at:
            return
        now = await db_time(db)
        if job.wake_at > now:
            return
        if run.doc.get("deleted"):
            cancel(run, job, "studio", now)
        if job.status == "running":
            if job.lease_until > now:
                job.wake_at = job.lease_until
                return
            recover(run, job, now, "WORKER_LOST")
        if job.status == "queued":
            publish = True
        elif job.status in {"recovering", "cancelling"}:
            if job.sandbox_phase in {"none", "destroyed"}:
                settle(db, run, job, now, error=job.error)
                return
            publish = False
        else:
            return
        # 若本中继退出，其他 API 进程可在 30 秒后接手。
        job.wake_at = now + timedelta(seconds=30)
        known_id = job.sandbox_id

    if publish:
        await deliver(run_id, task_id)
        return

    try:
        seen, gone = await asyncio.wait_for(
            reclaim(audit_tags(NAMESPACE, run_id, task_id), known_id), timeout=15,
        )
    except Exception as exc:
        log.warning("audit cleanup pending task=%s cause=%s", task_id, type(exc).__name__)
        seen = gone = False

    async with SessionLocal.begin() as db:
        run, job = await lock_attempt(db, run_id, task_id)
        if not job or job.status not in {"cancelling", "recovering"}:
            return
        now = await db_time(db)
        # 未确认的创建请求可能稍后才落地。即使扫描为空，也要持续观察到
        # 创建超时加上服务 TTL。
        confirmed = seen or known_id or (job.watch_until and now >= job.watch_until)
        if job.sandbox_phase == "destroyed" or (gone and confirmed):
            job.sandbox_phase = "destroyed"
            report = job.result
            job.result = None
            settle(db, run, job, now, error=job.error, report=report)
        else:
            job.wake_at = now + timedelta(seconds=RECHECK_SECONDS)


async def sweep_once():
    async with SessionLocal() as db:
        rows = (await db.execute(
            select(AuditAttempt.run_id, AuditAttempt.id)
            .where(AuditAttempt.namespace == NAMESPACE, AuditAttempt.wake_at <= func.now())
            .order_by(AuditAttempt.wake_at).limit(16)
        )).all()
    # 在 run 锁下再次核对。多个 API 副本可能看到同一批行。
    for outcome in await asyncio.gather(*(reconcile(*row) for row in rows), return_exceptions=True):
        if isinstance(outcome, Exception):
            log.error("audit relay failed cause=%s", type(outcome).__name__)


async def run_relay():
    while True:
        try:
            await sweep_once()
        except Exception as exc:
            log.error("audit scan failed cause=%s", type(exc).__name__)
        await asyncio.sleep(1)
