from typing import Literal
import hashlib
from asyncio import to_thread

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Header,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apps.admin_api.routers import studio
from packages.database.models import AssetFile, AssetFileVersion, StudioRun, AuditAttempt
from packages.database.session import get_db
from packages.queue.jobs import (
    MAX_ATTEMPTS, NAMESPACE, RETRYABLE, cancel, current_attempt, db_time, enqueue, key_digest,
)
from packages.queue.state import can_enqueue_job
from packages.security.auth import get_current_user
from packages.services.file_service import (
    DEFAULT_BIND_CHAIN,
    FileService,
    FileServiceError,
)
from packages.services.user_service import Principal
from packages.storage.file_security import (
    ABSOLUTE_MAX_BYTES,
    safe_content_disposition,
)
from packages.storage.object_store import get_object_store

router = APIRouter(prefix="/api/v1/files", tags=["企业文件与多模态附件"])


def _serialize_file(file_row: AssetFile, version_row: AssetFileVersion | None = None) -> dict:
    item = {
        "id": file_row.id,
        "tenant_id": file_row.tenant_id,
        "project_id": file_row.project_id,
        "owner_id": file_row.owner_id,
        "filename": file_row.filename,
        "media_kind": file_row.media_kind,
        "mime_type": file_row.mime_type,
        "status": file_row.status,
        "current_version": file_row.current_version,
        "created_at": file_row.created_at.isoformat() if file_row.created_at else None,
        "updated_at": file_row.updated_at.isoformat() if file_row.updated_at else None,
    }
    if version_row is not None:
        item["latest_version"] = _serialize_version(version_row)
    return item


def _serialize_version(version_row: AssetFileVersion) -> dict:
    return {
        "id": version_row.id,
        "file_id": version_row.file_id,
        "version": version_row.version,
        "bucket": version_row.bucket,
        "object_key": version_row.object_key,
        "etag": version_row.etag,
        "size_bytes": version_row.size_bytes,
        "sha256": version_row.sha256,
        "mime_type": version_row.mime_type,
        "metadata": version_row.metadata_json,
        "uploaded_by": version_row.uploaded_by,
        "created_at": version_row.created_at.isoformat() if version_row.created_at else None,
    }


def _service(db: AsyncSession) -> FileService:
    return FileService(db=db, store=get_object_store())


def _raise_http(exc: FileServiceError):
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


class StatusUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["draft", "published", "archived"]


class GrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=64)
    action: Literal["file:read", "file:bind", "file:sandbox"]


class BindBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=1, max_length=64)
    file_id: str = Field(min_length=1, max_length=64)
    version: int | None = Field(default=None, ge=1)


@router.post("", status_code=201)
async def upload_file(
    file: UploadFile = File(...),
    project_id: str = Form(..., min_length=1, max_length=64),
    file_id: str | None = Form(default=None),
    publish: bool = Form(default=False),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # 流式按块读取并硬限制字节数，防止超大请求体直接耗尽内存
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > ABSOLUTE_MAX_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"文件超过平台最大限制（{ABSOLUTE_MAX_BYTES // (1024 * 1024)} MB）。",
            )
        chunks.append(chunk)
    data = b"".join(chunks)

    service = _service(db)
    try:
        file_row, version_row = await service.upload(
            user=user,
            project_id=project_id,
            raw_filename=file.filename or "upload.bin",
            data=data,
            declared_mime=file.content_type,
            file_id=file_id or None,
            publish=publish,
        )
        await db.commit()
        await db.refresh(file_row)
    except FileServiceError as exc:
        await db.rollback()
        _raise_http(exc)
    except Exception:
        await db.rollback()
        raise

    return _serialize_file(file_row, version_row)


@router.get("")
async def list_files(
    project_id: str | None = Query(default=None, max_length=64),
    media_kind: str | None = Query(default=None, max_length=16),
    status: str | None = Query(default=None, max_length=24),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        rows = await service.list_files(
            user=user, project_id=project_id, media_kind=media_kind, status=status,
        )
    except FileServiceError as exc:
        _raise_http(exc)
    items = [_serialize_file(f, v) for f, v in rows]
    return {"total": len(items), "items": items}


@router.get("/binding-targets")
async def list_binding_targets(
    q: str = Query(default="", max_length=100),
    offset: int = Query(default=0, ge=0),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    permissions = set(user.permissions)
    if "agent:invoke" not in permissions or not permissions.intersection(
        {"file:bind", "file:sandbox", "file:manage"}
    ):
        raise HTTPException(403, "当前账号无权选择任务。")

    stmt = studio.scope(user).where(
        func.coalesce(StudioRun.doc["mode"].as_string(), "") != "quote-analysis"
    )
    if q.strip():
        term = q.strip()
        stmt = stmt.where(or_(
            StudioRun.id == term,
            StudioRun.doc["name"].as_string().icontains(term, autoescape=True),
            StudioRun.doc["title"].as_string().icontains(term, autoescape=True),
            StudioRun.doc["text"].as_string().icontains(term, autoescape=True),
            StudioRun.doc["raw_text"].as_string().icontains(term, autoescape=True),
            StudioRun.doc["goal"].as_string().icontains(term, autoescape=True),
            StudioRun.doc["state"]["raw_text"].as_string().icontains(term, autoescape=True),
            StudioRun.doc["state"]["goal"].as_string().icontains(term, autoescape=True),
        ))
    rows = list((await db.scalars(
        stmt.order_by(StudioRun.updated.desc(), StudioRun.id.desc()).offset(offset).limit(51)
    )).all())
    return {
        "has_more": len(rows) > 50,
        "items": [
            {
                "id": row.id,
                "name": row.doc.get("title") or row.doc.get("name") or "未命名任务",
                "summary": str(next((
                    value for key in ("raw_text", "text", "goal")
                    if (value := studio.summary_source(row.doc).get(key))
                ), ""))[:80],
                "status": row.doc.get("status"),
                "mode": row.doc.get("mode"),
                "updated": row.updated.isoformat() if row.updated else "",
            }
            for row in rows[:50]
        ],
    }


@router.get("/{file_id}")
async def get_file_detail(
    file_id: str,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        file_row, versions, grants = await service.get_detail(user=user, file_id=file_id)
    except FileServiceError as exc:
        _raise_http(exc)

    return {
        "file": _serialize_file(file_row, versions[0] if versions else None),
        "versions": [_serialize_version(v) for v in versions],
        "grants": [
            {
                "user_id": g.user_id,
                "action": g.action,
                "granted_by": g.granted_by,
                "created_at": g.created_at.isoformat() if g.created_at else None,
            }
            for g in grants
        ],
    }


@router.patch("/{file_id}/status")
async def update_file_status(
    file_id: str,
    body: StatusUpdateBody,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        file_row = await service.update_status(user=user, file_id=file_id, status=body.status)
        await db.commit()
        await db.refresh(file_row)
    except FileServiceError as exc:
        await db.rollback()
        _raise_http(exc)
    return _serialize_file(file_row)


@router.post("/{file_id}/grants", status_code=201)
async def grant_file_access(
    file_id: str,
    body: GrantBody,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        grant = await service.grant_access(
            user=user,
            file_id=file_id,
            target_user_id=body.user_id,
            action=body.action,
        )
        await db.commit()
    except FileServiceError as exc:
        await db.rollback()
        _raise_http(exc)
    return {
        "file_id": grant.file_id,
        "user_id": grant.user_id,
        "action": grant.action,
        "granted_by": grant.granted_by,
    }


@router.get("/{file_id}/preview")
async def preview_office_file(
    file_id: str, version: int | None = Query(default=None, ge=1),
    user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Read-only Office preview, using the same authorization as file access."""
    import asyncio
    from packages.storage import ooxml
    try:
        handle = await _service(db).open_download(user, file_id, version)
    except FileServiceError as exc:
        _raise_http(exc)
    mime = handle.version.mime_type
    if mime not in (ooxml.DOCX, ooxml.XLSX):
        raise HTTPException(415, "此接口仅用于 Office 文档预览")
    if handle.version.size_bytes > 20 * 1024 * 1024:
        raise HTTPException(413, "文档超过在线预览大小限制")
    def extract():
        data = bytearray()
        for chunk in handle.chunks:
            data.extend(chunk)
            if len(data) > 20 * 1024 * 1024:
                raise ValueError("文档超过在线预览大小限制")
        from itertools import islice
        return [p[:100000] for p in islice(ooxml.pages(bytes(data), mime), 30)]
    try:
        pages = await asyncio.to_thread(extract)
    except (ValueError, KeyError):
        raise HTTPException(422, "文档损坏或无法安全预览") from None
    from fastapi.responses import JSONResponse
    return JSONResponse({"pages": pages, "kind": "sheet" if mime == ooxml.XLSX else "document"},
                        headers={"Cache-Control": "no-store"})


@router.get("/{file_id}/content")
async def download_file_content(
    file_id: str,
    version: int | None = Query(default=None, ge=1),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        handle = await service.open_download(
            user=user,
            file_id=file_id,
            version=version,
            require_published=False,
        )
    except FileServiceError as exc:
        _raise_http(exc)

    headers = {
        "Content-Disposition": safe_content_disposition(handle.file.filename),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
        "X-File-Version": str(handle.version.version),
        "X-File-SHA256": handle.version.sha256,
        "Content-Length": str(handle.version.size_bytes),
    }
    if handle.version.etag:
        headers["ETag"] = f'"{handle.version.etag}"'
    if handle.version.mime_type == "text/html":
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"

    return StreamingResponse(
        handle.chunks,
        media_type=handle.version.mime_type,
        headers=headers,
    )


def _verified_file_bytes(handle, limit: int) -> bytes:
    if handle.version.size_bytes > limit:
        raise HTTPException(413, "文件超过读取大小限制。")
    data = bytearray()
    for chunk in handle.chunks:
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, "文件超过读取大小限制。")
    if len(data) != handle.version.size_bytes or hashlib.sha256(data).hexdigest() != handle.version.sha256:
        raise ValueError("artifact digest mismatch")
    return bytes(data)


@router.get("/{file_id}/web-preview")
async def preview_generated_web(
    file_id: str, version: int = Query(ge=1),
    user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    from fastapi.responses import JSONResponse
    from packages.orchestration.static_web import (
        ARTIFACT_KIND, LEGACY_ARTIFACT_KIND, MAX_ARTIFACT_BYTES, PROJECT, StaticPage, render_page,
    )

    try:
        handle = await _service(db).open_download(user, file_id, version)
    except FileServiceError as exc:
        _raise_http(exc)
    metadata = handle.version.metadata_json or {}
    kind = metadata.get("artifact_kind")
    if handle.file.project_id != PROJECT or kind not in {ARTIFACT_KIND, LEGACY_ARTIFACT_KIND}:
        raise HTTPException(404, "网页不存在或不可访问。")
    try:
        data = await to_thread(_verified_file_bytes, handle, MAX_ARTIFACT_BYTES)
        if kind == LEGACY_ARTIFACT_KIND:
            page = StaticPage.model_validate_json(data)
            result = {"title": page.title, "html": render_page(page)}
        else:
            if handle.version.mime_type != "text/html" or metadata.get("object_backend") != "coding_minio":
                raise ValueError("invalid HTML artifact format")
            result = {"title": metadata.get("title") or "网页预览", "html": data.decode("utf-8")}
    except (OSError, BotoCoreError, ClientError):
        raise HTTPException(503, "对象存储暂不可用。") from None
    except ValueError:
        raise HTTPException(422, "网页文件未通过完整性检查。") from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/{file_id}/coding-source")
async def download_coding_source(
    file_id: str, version: int = Query(ge=1),
    user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    from fastapi.responses import Response
    from packages.orchestration.coding_project import (
        ARTIFACT_KIND, LEGACY_ARTIFACT_KIND, MAX_SOURCE_BYTES, PROJECT, SourceProject, make_source_zip,
    )

    try:
        handle = await _service(db).open_download(user, file_id, version)
    except FileServiceError as exc:
        _raise_http(exc)
    metadata = handle.version.metadata_json or {}
    kind = metadata.get("artifact_kind")
    if handle.file.project_id != PROJECT or kind not in {ARTIFACT_KIND, LEGACY_ARTIFACT_KIND}:
        raise HTTPException(404, "源码包不存在或不可访问。")
    try:
        source = await to_thread(_verified_file_bytes, handle, 2 * MAX_SOURCE_BYTES)
        if kind == LEGACY_ARTIFACT_KIND:
            source = make_source_zip(SourceProject.model_validate_json(source))
        elif handle.version.mime_type != "application/zip" or metadata.get("object_backend") != "coding_minio":
            raise ValueError("invalid ZIP artifact format")
    except (OSError, BotoCoreError, ClientError):
        raise HTTPException(503, "对象存储暂不可用。") from None
    except (ValueError, SyntaxError):
        raise HTTPException(422, "源码包未通过完整性检查。") from None
    return Response(source, media_type="application/zip", headers={
        "Content-Disposition": safe_content_disposition(f"coding-project-v{version}.zip"),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/bindings", status_code=201)
async def bind_file_to_task(
    body: BindBody,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    run = await db.get(StudioRun, body.run_id)
    if run and run.tenant == user.tenant_id and run.doc.get("mode") == "quote-analysis":
        raise HTTPException(409, "报价分析的清单已冻结")
    try:
        binding = await service.bind_to_task(
            user=user,
            run_id=body.run_id,
            file_id=body.file_id,
            version=body.version,
            agent_chain=DEFAULT_BIND_CHAIN,
        )
        await db.commit()
    except FileServiceError as exc:
        await db.rollback()
        _raise_http(exc)
    return {
        "run_id": binding.run_id,
        "file_id": binding.file_id,
        "project_id": binding.project_id,
        "pinned_version": binding.pinned_version,
        "agent_chain": binding.agent_chain,
    }


@router.get("/bindings/{run_id}")
async def list_task_bindings(
    run_id: str,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        items = await service.list_bindings(user=user, run_id=run_id)
    except FileServiceError as exc:
        _raise_http(exc)
    return {"total": len(items), "items": items}


class AuditControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=64)


def _receipt(job, replayed=False):
    return {
        "run_id": job.run_id, "task_id": job.id, "status": job.status,
        "attempt": job.number, "replayed": replayed,
        "status_url": f"/api/v1/files/bindings/{job.run_id}/sandbox-audit",
        "events_url": f"/api/v1/studio/{job.run_id}/stream",
    }


async def _owned_run(db, user, run_id, *, lock=False):
    stmt = studio.scope(user).where(StudioRun.id == run_id)
    # 从同一修订版本读取状态和报告。写入方始终先锁定 run。
    run = await db.scalar(stmt.with_for_update(read=not lock))
    if run is None:
        raise HTTPException(404, "审计任务不存在或不可访问")
    return run


@router.get("/bindings/{run_id}/sandbox-audit")
async def get_bound_sandbox_audit(
    run_id: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    run = await _owned_run(db, user, run_id)
    state = run.doc.get("state") or {}
    if not state.get("job_status"):
        raise HTTPException(404, "审计任务不存在或不可访问")
    job = await db.get(AuditAttempt, state["task_id"])
    if job and (job.run_id != run.id or job.namespace != NAMESPACE):
        raise HTTPException(404, "审计任务不存在或不可访问")
    status = job.status if job else state["job_status"]
    return {
        "run_id": run_id, "task_id": state["task_id"], "status": status,
        "report": run.doc.get("audit_report") if status == "completed" else None,
        "error_code": job.error if job else state.get("error_code"),
        "attempt": job.number if job else 1, "max_attempts": MAX_ATTEMPTS,
        "can_retry": bool(job and status in RETRYABLE and job.number < MAX_ATTEMPTS),
        "cleanup_pending": status in {"recovering", "cancelling"},
        "next_retry_at": job.available_at if job and job.retry_of and status == "queued" else None,
    }


async def _submit(db, run_id, user, key, retry_of=None):
    digest = key_digest(user, key)
    async with db.begin_nested():
        run = await _owned_run(db, user, run_id, lock=True)
        if run.doc.get("mode") == "quote-analysis":
            raise HTTPException(409, "请使用报价分析任务入口")
        try:
            bindings = await _service(db).list_bindings(user=user, run_id=run_id)
        except FileServiceError as exc:
            _raise_http(exc)
        frozen = sorted(
            [{"file_id": b["file_id"], "version": b["pinned_version"], "sha256": b["sha256"]}
             for b in bindings], key=lambda b: b["file_id"],
        )
        if digest:
            existing = await db.scalar(select(AuditAttempt).where(AuditAttempt.request_key == digest))
            if existing:
                if (existing.run_id, existing.bindings, existing.retry_of) != (run_id, frozen, retry_of):
                    raise HTTPException(409, "同一幂等键对应的任务或附件已变更")
                return _receipt(existing, replayed=True)
        if not bindings:
            raise HTTPException(422, "该任务尚未绑定任何文件附件")
        previous = await current_attempt(db, run)
        if retry_of:
            if not previous or previous.id != retry_of or previous.status not in RETRYABLE:
                raise HTTPException(409, "执行轮次已变化或当前状态不可重试")
            if frozen != previous.bindings:
                raise HTTPException(409, "重试须使用原附件与版本，请确认新版本后重新提交")
        if not can_enqueue_job(run.doc) or run.doc.get("status") not in studio.terminal:
            raise HTTPException(409, "请等待原流程结束或查询当前审计状态")
        if previous and previous.status not in RETRYABLE:
            raise HTTPException(409, "当前状态不可再次提交")
        number = previous.number + 1 if previous else 1
        if number > MAX_ATTEMPTS:
            raise HTTPException(409, "本次运行已达到最大执行次数")
        job = enqueue(db, run, frozen, await db_time(db), actor=user.user_id,
                      number=number, request_key=digest, retry_of=retry_of)
        try:
            await db.flush()
        except IntegrityError as exc:
            # 不同 run 可能竞争同一租户/用户范围内的幂等键。
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise HTTPException(409, "幂等键或执行轮次已使用") from exc
            raise
        return _receipt(job)


@router.post("/bindings/{run_id}/sandbox-audit", status_code=202)
async def run_bound_sandbox_audit(
    run_id: str, user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=128),
):
    receipt = await _submit(db, run_id, user, idempotency_key)
    await db.commit()
    return receipt


@router.post("/bindings/{run_id}/sandbox-audit/retry", status_code=202)
async def retry_bound_sandbox_audit(
    run_id: str, body: AuditControl, user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=128),
):
    receipt = await _submit(db, run_id, user, idempotency_key, retry_of=body.task_id)
    await db.commit()
    return receipt


@router.post("/bindings/{run_id}/sandbox-audit/cancel", status_code=202)
async def cancel_bound_sandbox_audit(
    run_id: str, body: AuditControl, user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    async with db.begin_nested():
        run = await _owned_run(db, user, run_id, lock=True)
        job = await current_attempt(db, run)
        if not job or job.id != body.task_id:
            raise HTTPException(409, "执行轮次已变化，请刷新后再操作")
        cancel(run, job, user.user_id, await db_time(db))
    await db.commit()
    return _receipt(job)
