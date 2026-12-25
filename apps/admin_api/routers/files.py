import asyncio
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.admin_api.routers import studio
from packages.database.models import AssetFile, AssetFileVersion, StudioRun
from packages.database.session import SessionLocal, get_db
from packages.sandbox.opensandbox_runtime import (
    CleanupFailed,
    CommandTimedOut,
    SandboxCreateTimedOut,
    run_attachment_audit,
)
from packages.security.auth import get_current_user
from packages.services.file_service import (
    DEFAULT_SANDBOX_CHAIN,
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
    rows = await service.list_files(
        user=user,
        project_id=project_id,
        media_kind=media_kind,
        status=status,
    )
    items = [_serialize_file(f, v) for f, v in rows]
    return {"total": len(items), "items": items}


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

    return StreamingResponse(
        handle.chunks,
        media_type=handle.version.mime_type,
        headers=headers,
    )


@router.post("/bindings", status_code=201)
async def bind_file_to_task(
    body: BindBody,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)
    try:
        binding = await service.bind_to_task(
            user=user,
            run_id=body.run_id,
            file_id=body.file_id,
            version=body.version,
            agent_chain=DEFAULT_SANDBOX_CHAIN,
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


@router.post("/bindings/{run_id}/sandbox-audit")
async def run_bound_sandbox_audit(
    run_id: str,
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = _service(db)

    async def emit(kind: str, **fields):
        async with SessionLocal.begin() as event_db:
            run = await event_db.scalar(
                studio.scope(user).where(StudioRun.id == run_id).with_for_update()
            )
            if run is None:
                return
            studio.event(run, "沙箱附件核对", kind, "running", **fields)

    async def finish(status: str, **fields):
        async with SessionLocal.begin() as event_db:
            run = await event_db.scalar(
                studio.scope(user).where(StudioRun.id == run_id).with_for_update()
            )
            if run is None:
                return
            studio.event(run, "day05-files", "sandbox.audit.end", status, **fields)

    try:
        attachments = await service.load_bound_attachments_for_sandbox(
            user=user,
            run_id=run_id,
            agent_chain=DEFAULT_SANDBOX_CHAIN,
        )
    except FileServiceError as exc:
        await finish("denied", error_code=exc.code)
        _raise_http(exc)

    await emit(
        "file.reauth.passed",
        file_count=len(attachments),
        pinned_versions=[{"file_id": a.file_id, "version": a.version} for a in attachments],
    )

    try:
        report = await run_attachment_audit(
            attachments=attachments,
            run_id=run_id,
            emit=emit,
        )
    except SandboxCreateTimedOut:
        await finish("failed", error_code="SANDBOX_CREATE_TIMEOUT")
        raise HTTPException(504, "沙箱创建超时，已登记待回收", headers={"X-Run-ID": run_id})
    except CommandTimedOut:
        await finish("failed", error_code="COMMAND_TIMEOUT")
        raise HTTPException(504, "沙箱执行超时", headers={"X-Run-ID": run_id})
    except CleanupFailed:
        await finish("partial", error_code="CLEANUP_FAILED")
        raise HTTPException(502, "沙箱清理失败", headers={"X-Run-ID": run_id})
    except asyncio.CancelledError:
        await asyncio.shield(finish("cancelled", error_code="REQUEST_CANCELLED"))
        raise
    except Exception as exc:
        await finish("failed", error_code="SANDBOX_ERROR", error_type=type(exc).__name__)
        raise HTTPException(502, "沙箱执行失败", headers={"X-Run-ID": run_id})

    await finish(
        "completed",
        file_count=report["file_count"],
        total_shots=report["total_shots"],
        all_verified=report["all_verified"],
    )
    return {"run_id": run_id, "report": report}
