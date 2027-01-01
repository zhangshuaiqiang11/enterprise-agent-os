"""One bounded consumer per API process. Jobs survive API restarts in PostgreSQL."""
import asyncio
import hashlib
import logging
import time
from datetime import timedelta

from sqlalchemy import select, update

from packages.database.models import AssetFile, AssetFileVersion
from packages.knowledge import milvus_store, multimodal
from packages.database.session import SessionLocal
from packages.storage.object_store import get_object_store
from .library_models import Document, Library, Passage, Revision, now, uid

log = logging.getLogger("uvicorn.error")
LEASE = timedelta(seconds=90)


async def claim():
    async with SessionLocal.begin() as db:
        job = await db.scalar(
            select(Revision).join(Document).join(Library)
            .where(~Document.removed, ~Library.removed,
                   (Revision.status == "queued") |
                   ((Revision.status == "running") & (Revision.expires < now())))
            .order_by(Revision.created_at).limit(1)
            .with_for_update(of=Revision, skip_locked=True)
        )
        if job is None:
            return None
        if job.attempts >= 3:
            job.status, job.error = "failed", "建库进程多次中断，请重新构建"
            return None
        job.attempts += 1
        job.status, job.lease, job.expires = "running", uid(), now() + LEASE
        job.steps = [s for s in job.steps if s["name"] == "上传校验"]
        return job


def owns(job):
    return (Revision.id == job.id, Revision.status == "running", Revision.lease == job.lease)


async def source_available(db, job):
    return bool(await db.scalar(select(AssetFile.id)
        .join(AssetFileVersion, AssetFileVersion.file_id == AssetFile.id)
        .where(AssetFile.id == job.asset_file_id, AssetFile.status == "published",
               AssetFileVersion.version == job.asset_version,
               AssetFileVersion.tenant_id == AssetFile.tenant_id,
               AssetFileVersion.sha256 == job.digest)))


async def library_policy(db, job):
    from packages.knowledge.library_access import capabilities, subjects
    from packages.services.user_service import UserService
    policy = await db.scalar(select(Library).join(Document, Document.library_id == Library.id)
                             .where(Document.id == job.document_id))
    if not policy or policy.removed:
        raise ValueError("知识库已下架")
    owner = await UserService(db).get_principal(policy.owner_id)
    if not capabilities(policy, owner, await subjects(db, owner))["write"]:
        raise ValueError("知识库写入权限或属性策略已变更")
    return policy


async def persist(job, **values):
    async with SessionLocal.begin() as db:
        result = await db.execute(update(Revision).where(*owns(job))
                                  .values(expires=now() + LEASE, **values))
        if result.rowcount != 1:
            raise RuntimeError("job no longer owned")


async def index(job, store):
    from .pipeline import build

    loop = asyncio.get_running_loop()
    steps = job.steps.copy()
    started = time.monotonic()

    def step(name, status, detail=""):
        nonlocal started
        if status == "running":
            started = time.monotonic()
            steps.append(dict(name=name, status=status, ms=0, detail=detail))
        else:
            steps[-1].update(status=status, ms=round((time.monotonic()-started)*1000, 2),
                             detail=detail)
        asyncio.run_coroutine_threadsafe(persist(job, steps=steps), loop).result(timeout=30)

    def prepare():
        token = multimodal.external_allowed.set(allow_external)
        try:
            step("读取与校验原件", "running")
            data = store.read_bytes(job.object_key)
            if hashlib.sha256(data).hexdigest() != job.digest:
                raise ValueError("原件摘要不匹配，已停止建库")
            step("读取与校验原件", "done", f"{len(data)} B")
            rows = build(data, job.mime, job.config, step, job.edits)
            if vector_backend == "milvus" and rows:
                step("写入 Milvus", "running", "写入版本隔离的向量索引")
                milvus_store.MilvusStore(library_id, vector_config).upsert(tenant_id, job.id, rows)
                step("写入 Milvus", "done", f"{len(rows)} 个向量")
            return rows
        finally:
            multimodal.external_allowed.reset(token)

    try:
        async with SessionLocal() as db:
            if not await source_available(db, job):
                raise ValueError("原件已归档或不可用")
            policy = await library_policy(db, job)
            if not policy or policy.removed:
                raise ValueError("知识库已下架")
            allow_external, policy_revision = policy.allow_external, policy.revision
            vector_backend, vector_config = policy.vector_store, dict(policy.vector_config)
            library_id, tenant_id = policy.id, policy.tenant_id
            if job.config["model"] == "text-embedding-v4" and not allow_external:
                raise ValueError("知识库策略禁止向模型网关发送资料")
        task = asyncio.create_task(asyncio.to_thread(prepare))
        while not (await asyncio.wait({task}, timeout=25))[0]:
            await persist(job)
        rows = task.result()
        if not rows:
            raise ValueError("未提取到可索引文本")
        started = time.monotonic()
        steps.append(dict(name="索引写入与核验", status="running", ms=0, detail=""))
        await persist(job, steps=steps)
        async with SessionLocal.begin() as db:
            current = await db.scalar(select(Revision).where(*owns(job)).with_for_update())
            if not current:
                return
            if not await source_available(db, current):
                raise ValueError("原件已归档或不可用")
            policy = await library_policy(db, current)
            if not policy or policy.removed or policy.revision != policy_revision:
                raise ValueError("知识库策略已变更，请重新建库")
            # Re-parsing must not shift a correction onto an unrelated passage.
            if job.edits:
                originals = dict((await db.execute(
                    select(Passage.position, Passage.original).join(Revision).where(
                        Revision.document_id == job.document_id, Revision.version == job.parent,
                        Passage.position.in_([int(i) for i in job.edits]))
                )).all())
                fresh = {r["index"]: r["original"] for r in rows}
                if any(i not in originals or originals[i] != fresh.get(i) for i in map(int, job.edits)):
                    raise ValueError("切片边界已变化，请重新预览并修订")
            db.add_all([Passage(id=milvus_store.passage_id(job.id, r["index"]),
                                revision_id=job.id, position=r["index"], page=r["page"],
                                text=r["text"], original=r["original"], vector=r["vector"],
                                context=r.get("context"))
                        for r in rows])
            await db.flush()
            steps[-1].update(status="done", detail=f"{len(rows)} 个切片 · 待确认发布",
                             ms=round((time.monotonic()-started)*1000, 2))
            current.count, current.status, current.steps = len(rows), "draft", steps
            current.lease = current.expires = None
    except Exception as exc:
        log.warning("knowledge job %s failed: %s", job.id, type(exc).__name__)
        error = (str(exc)[:180] if type(exc) is ValueError else
                 "建库失败，请检查原件、存储与模型后重试")
        if steps and steps[-1]["status"] == "running":
            steps[-1].update(status="failed", detail=error, ms=round((time.monotonic()-started)*1000, 2))
        await persist(job, steps=steps, error=error, status="failed", lease=None)


async def run_jobs():
    while True:
        try:
            job = await claim()
            if job:
                await index(job, get_object_store())
            else:
                await asyncio.sleep(1)
        except Exception as exc:
            log.warning("kb consumer paused: %s", type(exc).__name__)
            await asyncio.sleep(10)
