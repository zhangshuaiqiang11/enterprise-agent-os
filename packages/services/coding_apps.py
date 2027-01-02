"""Owner- and tenant-scoped lifecycle for private Coding Agent previews."""

from datetime import datetime, timedelta, timezone
import logging
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import CodingAppRun
from packages.sandbox.coding_app_runtime import (
    CodingRuntimeError,
    RUN_LIMIT_SECONDS,
    build_runtime_bundle,
    start_runtime,
    stop_runtime,
)
from packages.services.file_service import FileService, FileServiceError
from packages.services.user_service import Principal
from packages.storage.coding_artifacts import RUNTIME_KIND, RUNTIME_PROJECT, ZIP_KIND
from packages.storage.object_store import get_coding_object_store, get_object_store

logger = logging.getLogger(__name__)


def _not_found() -> HTTPException:
    return HTTPException(404, "项目运行记录不存在或当前无权访问。")


async def _open_source(db: AsyncSession, user: Principal, file_id: str, version: int):
    if not {"agent:invoke", "file:read", "file:write"} <= set(user.permissions):
        raise HTTPException(403, "启动私有应用需要模型调用及文件读写权限。")
    try:
        handle = await FileService(db, get_object_store()).open_download(
            user, file_id, version, require_published=False
        )
    except FileServiceError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    if handle.file.owner_id != user.user_id or handle.file.tenant_id != user.tenant_id:
        raise _not_found()
    if (handle.version.metadata_json or {}).get("artifact_kind") != ZIP_KIND:
        raise HTTPException(422, "请选择工作台生成的 Vue + FastAPI 项目源码版本。")
    return handle


async def launch_coding_app(
    db: AsyncSession, user: Principal, file_id: str, version: int
) -> CodingAppRun:
    """Build a stored full-stack source package, then start it with default-deny egress."""
    handle = await _open_source(db, user, file_id, version)
    source_zip = await __import__("asyncio").to_thread(lambda: b"".join(handle.chunks))
    run_id = uuid4().hex
    now = datetime.now(timezone.utc)
    record = CodingAppRun(
        id=run_id,
        tenant_id=user.tenant_id,
        owner_id=user.user_id,
        source_file_id=file_id,
        source_version=version,
        status="building",
        expires_at=now + timedelta(minutes=15),
    )
    db.add(record)
    await db.commit()

    sandbox_id: str | None = None
    try:
        payload = await build_runtime_bundle(source_zip, run_id, user.user_id, user.tenant_id)
        try:
            build_file, build_version = await FileService(db, get_coding_object_store()).upload(
                user,
                RUNTIME_PROJECT,
                "runtime.tgz",
                payload,
                "application/gzip",
                artifact_kind=RUNTIME_KIND,
                artifact_title="Vue + FastAPI 隔离构建制品",
            )
            await db.commit()
        except FileServiceError as exc:
            await db.rollback()
            raise HTTPException(exc.status_code, exc.message) from exc
        record.bundle_file_id = build_file.id
        record.bundle_version = build_version.version
        record.status = "starting"
        await db.commit()

        sandbox_id = await start_runtime(payload, run_id, user.user_id, user.tenant_id)
        record.sandbox_id = sandbox_id
        record.status = "running"
        record.failure_code = None
        record.expires_at = datetime.now(timezone.utc) + timedelta(seconds=RUN_LIMIT_SECONDS)
        await db.commit()
        return record
    except HTTPException:
        record.status = "failed"
        record.failure_code = "BUILD_ARTIFACT_STORAGE_FAILED"
        await db.commit()
        raise
    except CodingRuntimeError as exc:
        record.status = "failed"
        record.failure_code = exc.code
        await db.commit()
        raise HTTPException(422 if exc.code.startswith(("SOURCE_", "FULLSTACK_", "API_", "FRONTEND_", "BACKEND_")) else 503,
                            "项目没有通过隔离构建或启动检查。请查看运行详情后调整源码。") from exc
    except Exception as exc:
        if sandbox_id:
            try:
                await stop_runtime(sandbox_id)
            except Exception:
                logger.warning("coding_app_partial_runtime_cleanup_failed run=%s", run_id)
        record.status = "failed"
        record.failure_code = "CODING_APP_START_FAILED"
        await db.commit()
        logger.warning("coding_app_launch_failed run=%s error_type=%s", run_id, type(exc).__name__)
        raise HTTPException(503, "隔离构建或预览启动失败，源码仍保存在私有文件库。") from exc


async def owned_run(db: AsyncSession, user: Principal, run_id: str) -> CodingAppRun:
    record = await db.scalar(
        select(CodingAppRun).where(
            CodingAppRun.id == run_id,
            CodingAppRun.tenant_id == user.tenant_id,
            CodingAppRun.owner_id == user.user_id,
        )
    )
    if record is None:
        raise _not_found()
    if record.status == "running" and record.expires_at <= datetime.now(timezone.utc):
        if record.sandbox_id:
            try:
                await stop_runtime(record.sandbox_id)
            except Exception:
                logger.warning("coding_app_expire_cleanup_failed run=%s", record.id)
        record.status = "expired"
        record.failure_code = None
        await db.commit()
    return record


async def authorize_preview(db: AsyncSession, user: Principal, record: CodingAppRun) -> None:
    if record.owner_id != user.user_id or record.tenant_id != user.tenant_id:
        raise _not_found()
    if not {"file:read", "agent:invoke"} <= set(user.permissions):
        raise _not_found()
    if record.status != "running" or not record.sandbox_id:
        raise HTTPException(410, "该预览已停止或已过期。")
    if record.expires_at <= datetime.now(timezone.utc):
        if record.sandbox_id:
            try:
                await stop_runtime(record.sandbox_id)
            except Exception:
                logger.warning("coding_app_expire_cleanup_failed run=%s", record.id)
        record.status = "expired"
        record.failure_code = None
        await db.commit()
        raise HTTPException(410, "该预览已停止或已过期。")

    files = FileService(db, get_coding_object_store())
    for file_id, version, expected_kind in (
        (record.source_file_id, record.source_version, ZIP_KIND),
        (record.bundle_file_id, record.bundle_version, RUNTIME_KIND),
    ):
        if not file_id or not version:
            raise _not_found()
        try:
            handle = await files.open_download(user, file_id, version, require_published=False)
        except FileServiceError as exc:
            raise _not_found() from exc
        if (handle.file.owner_id != user.user_id
                or (handle.version.metadata_json or {}).get("artifact_kind") != expected_kind):
            raise _not_found()


async def stop_coding_app(db: AsyncSession, user: Principal, run_id: str) -> CodingAppRun:
    record = await owned_run(db, user, run_id)
    if record.status == "running" and record.sandbox_id:
        try:
            await stop_runtime(record.sandbox_id)
        except Exception as exc:
            logger.warning("coding_app_stop_failed run=%s error_type=%s", run_id, type(exc).__name__)
    if record.status not in {"stopped", "expired"}:
        record.status = "stopped"
        record.failure_code = None
        await db.commit()
    return record


def serialize_run(record: CodingAppRun) -> dict:
    return {
        "run_id": record.id,
        "status": record.status,
        "source_file_id": record.source_file_id,
        "source_version": record.source_version,
        "bundle_file_id": record.bundle_file_id,
        "bundle_version": record.bundle_version,
        "expires_at": record.expires_at.isoformat(),
        "failure_code": record.failure_code,
    }
