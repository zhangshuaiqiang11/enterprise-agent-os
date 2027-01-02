from collections.abc import Iterator
from dataclasses import dataclass
import asyncio
import hashlib
import logging
from uuid import uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    AssetFile,
    AssetFileGrant,
    AssetFileVersion,
    StudioRun,
    TaskFileBinding,
    User,
)
from packages.sandbox.opensandbox_runtime import SandboxAttachment
from packages.security.policy import DEFAULT_FILE_CHAIN, authorize
from packages.services.user_service import Principal
from packages.storage.file_security import (
    FileValidationError,
    build_object_key,
    sniff_and_validate,
    validate_project_id,
)
from packages.storage.coding_artifacts import CODING_PROJECTS, FORMATS, generated_artifact
from packages.storage.object_store import ObjectStore, get_coding_object_store

logger = logging.getLogger(__name__)

VALID_STATUSES = frozenset({"draft", "published", "archived"})
DEFAULT_SANDBOX_CHAIN = ("producer-agent", "sandbox-agent")
DEFAULT_BIND_CHAIN = ("producer-agent",)
GRANTABLE_ACTIONS = frozenset({"file:read", "file:bind", "file:sandbox"})


class FileServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class FileStreamHandle:
    file: AssetFile
    version: AssetFileVersion
    chunks: Iterator[bytes]


def _has_admin_override(user: Principal) -> bool:
    return "admin" in user.roles or "file:manage" in user.permissions


def _effective_file_permissions(user: Principal, file_row: AssetFile) -> tuple[str, ...]:
    """文件读取遵守显式 RBAC，所有者身份仅参与 ACL 判断。"""
    return tuple(user.permissions)


def _check_can_manage(user: Principal, file_row: AssetFile) -> None:
    if file_row.tenant_id != user.tenant_id:
        raise FileServiceError("NOT_FOUND", "文件不存在或不可访问。", 404)
    if file_row.owner_id != user.user_id and not _has_admin_override(user):
        raise FileServiceError("FORBIDDEN", "只有文件所有者或管理员可变更该文件。", 403)


class FileService:
    def __init__(self, db: AsyncSession, store: ObjectStore):
        self.db = db
        self.store = store

    async def _knowledge_owner(self, file_row):
        if not (getattr(file_row, "project_id", "") or "").startswith("kb-"):
            return None
        from packages.knowledge.library_models import Document, Library, Revision
        return await self.db.scalar(select(Library.owner_id).join(Document, Document.library_id == Library.id)
            .join(Revision, Revision.document_id == Document.id)
            .where(Revision.asset_file_id == file_row.id, Library.tenant_id == file_row.tenant_id).limit(1))

    async def _check_knowledge_owner(self, user, file_row):
        owner = await self._knowledge_owner(file_row)
        if owner and owner != user.user_id:
            raise FileServiceError("NOT_VISIBLE", "文件不存在或不可访问。", 404)
        return owner

    async def _get_file_in_tenant(self, tenant_id: str, file_id: str, for_update: bool = False) -> AssetFile | None:
        stmt = select(AssetFile).where(
            AssetFile.id == file_id,
            AssetFile.tenant_id == tenant_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def _has_grant(self, file_id: str, user_id: str, action: str) -> bool:
        grant = await self.db.scalar(
            select(AssetFileGrant).where(
                AssetFileGrant.file_id == file_id,
                AssetFileGrant.user_id == user_id,
                AssetFileGrant.action == action,
            )
        )
        return grant is not None

    async def _authorize_file_action(
        self,
        user: Principal,
        file_row: AssetFile,
        action: str,
        agent_chain: tuple[str, ...],
        require_published: bool = True,
    ) -> None:
        if file_row.tenant_id != user.tenant_id:
            raise FileServiceError("NOT_VISIBLE", "文件不存在或不可访问。", 404)
        await self._check_knowledge_owner(user, file_row)

        is_owner = file_row.owner_id == user.user_id
        is_manager = _has_admin_override(user)
        has_acl = is_owner or is_manager or await self._has_grant(file_row.id, user.user_id, action)

        # 草稿文件仅所有者或管理员可查看/调试；进入任务或沙箱强制要求 published 状态
        effective_status = file_row.status
        if not require_published and (is_owner or is_manager) and effective_status == "draft":
            effective_status = "published"

        decision = authorize(
            user_permissions=_effective_file_permissions(user, file_row),
            agent_chain=agent_chain,
            action=action,
            resource_status=effective_status,
            has_acl=has_acl,
        )
        if not decision.allowed:
            # 统一对外部返回 404 防止资源 ID 枚举，但在内部日志保留精准拒绝原因
            logger.warning(
                "file_auth_denied tenant=%s user=%s file=%s action=%s reason=%s chain=%s",
                user.tenant_id,
                user.user_id,
                file_row.id,
                action,
                decision.reason,
                agent_chain,
            )
            status = 403 if decision.reason in ("RBAC_DENIED", "AGENT_ACCESS_DENIED", "AGENT_SCOPE_DENIED") else 404
            raise FileServiceError(decision.reason, "文件不存在或当前无权访问。", status)

    async def upload(
        self,
        user: Principal,
        project_id: str,
        raw_filename: str,
        data: bytes,
        declared_mime: str | None = None,
        file_id: str | None = None,
        publish: bool = False,
        knowledge: bool = False,
        *,
        artifact_kind: str | None = None,
        artifact_title: str | None = None,
    ) -> tuple[AssetFile, AssetFileVersion]:
        if "file:write" not in user.permissions and not _has_admin_override(user):
            raise FileServiceError("RBAC_DENIED", "缺少 file:write 上传权限。", 403)

        safe_project = validate_project_id(project_id)
        coding = artifact_kind in FORMATS
        if coding and (file_id or publish or knowledge):
            raise FileServiceError("INVALID_CODING_ARTIFACT", "生成制品必须作为独立的私有文件写入。", 422)
        try:
            sniffed = (generated_artifact(artifact_kind, safe_project, data) if coding
                       else sniff_and_validate(raw_filename, data, declared_mime))
        except FileValidationError as exc:
            raise FileServiceError(exc.code, exc.message, exc.status_code) from exc

        existing: AssetFile | None = None
        if file_id:
            existing = await self._get_file_in_tenant(user.tenant_id, file_id, for_update=True)
            if existing is None:
                raise FileServiceError("NOT_FOUND", "要更新的目标文件不存在。", 404)
            _check_can_manage(user, existing)
            if existing.project_id in CODING_PROJECTS:
                raise FileServiceError("CODING_ARTIFACT_MANAGED", "编码制品由工作台生成，不能通过普通上传替换。", 409)
            if await self._check_knowledge_owner(user, existing) and not knowledge:
                raise FileServiceError("KNOWLEDGE_MANAGED", "请在知识库中替换原件并重建索引。", 409)
            if existing.media_kind != sniffed.media_kind:
                raise FileServiceError(
                    "MEDIA_KIND_MISMATCH",
                    f"新版本媒体类型（{sniffed.media_kind}）与原文件（{existing.media_kind}）不一致。",
                    422,
                )
            next_version = existing.current_version + 1
            target_file_id = existing.id
            safe_project = existing.project_id
        else:
            target_file_id = f"f-{uuid4().hex[:16]}"
            next_version = 1

        store = get_coding_object_store() if coding else self.store
        storage_project = safe_project
        if coding:
            owner_segment = hashlib.sha256(user.user_id.encode()).hexdigest()[:24]
            storage_project = f"{safe_project}-{owner_segment}"
        object_key = build_object_key(
            tenant_id=user.tenant_id,
            project_id=storage_project,
            file_id=target_file_id,
            version=next_version,
            sha256=sniffed.sha256,
            extension=sniffed.extension,
        )

        # 先写对象存储，若后续数据库事务失败则执行补偿删除，防止产生孤儿对象
        stored = await asyncio.to_thread(store.put_bytes, object_key, data, sniffed.mime_type)
        try:
            if existing is None:
                file_row = AssetFile(
                    id=target_file_id,
                    tenant_id=user.tenant_id,
                    project_id=safe_project,
                    owner_id=user.user_id,
                    filename=sniffed.filename,
                    media_kind=sniffed.media_kind,
                    mime_type=sniffed.mime_type,
                    status="published" if publish else "draft",
                    current_version=1,
                )
                self.db.add(file_row)
                await self.db.flush()
                # 默认授予所有者读、绑定与沙箱使用 ACL
                for action in (("file:read",) if coding else GRANTABLE_ACTIONS):
                    self.db.add(
                        AssetFileGrant(
                            file_id=file_row.id,
                            user_id=user.user_id,
                            action=action,
                            granted_by=user.user_id,
                        )
                    )
            else:
                file_row = existing
                file_row.filename = sniffed.filename
                file_row.mime_type = sniffed.mime_type
                file_row.current_version = next_version
                if publish:
                    file_row.status = "published"

            version_row = AssetFileVersion(
                id=f"fv-{uuid4().hex[:16]}",
                file_id=file_row.id,
                tenant_id=user.tenant_id,
                version=next_version,
                bucket=stored.bucket,
                object_key=stored.key,
                etag=stored.etag,
                size_bytes=stored.size_bytes,
                sha256=sniffed.sha256,
                mime_type=sniffed.mime_type,
                metadata_json={
                    **sniffed.metadata,
                    **({"artifact_kind": artifact_kind} if artifact_kind else {}),
                    **({"title": artifact_title[:100]} if coding and artifact_title else {}),
                },
                uploaded_by=user.user_id,
            )
            self.db.add(version_row)
            await self.db.flush()
            return file_row, version_row
        except Exception:
            try:
                await asyncio.to_thread(store.delete, stored.key)
            except Exception:
                logger.exception("orphan_object_cleanup_failed key=%s", stored.key)
            raise

    async def list_files(
        self,
        user: Principal,
        project_id: str | None = None,
        media_kind: str | None = None,
        status: str | None = None,
    ) -> list[tuple[AssetFile, AssetFileVersion | None]]:
        decision = authorize(tuple(user.permissions), DEFAULT_FILE_CHAIN, "file:read", "published", True)
        if not decision.allowed:
            raise FileServiceError(decision.reason, "缺少文件读取权限。", 403)
        manager = _has_admin_override(user)
        owner = AssetFile.owner_id == user.user_id
        grant = select(AssetFileGrant.file_id).where(
            AssetFileGrant.file_id == AssetFile.id,
            AssetFileGrant.user_id == user.user_id,
            AssetFileGrant.action == "file:read",
        ).exists()
        # Align listing with detail/download: drafts only for owner/manager.
        # Archived files remain visible to management for restoration.
        visibility = AssetFile.status.in_(("draft", "published", "archived")) if manager else or_(
            owner, and_(AssetFile.status == "published", grant))
        stmt = select(AssetFile).where(AssetFile.tenant_id == user.tenant_id, visibility)
        if project_id:
            stmt = stmt.where(AssetFile.project_id == project_id.strip())
        if media_kind:
            stmt = stmt.where(AssetFile.media_kind == media_kind.strip())
        if status:
            stmt = stmt.where(AssetFile.status == status.strip())
        stmt = stmt.order_by(AssetFile.updated_at.desc())

        files = []
        for file_row in await self.db.scalars(stmt):
            owner = await self._knowledge_owner(file_row)
            if not owner or owner == user.user_id:
                files.append(file_row)
        if not files:
            return []

        file_ids = [f.id for f in files]
        versions = list(
            (
                await self.db.scalars(
                    select(AssetFileVersion).join(
                        AssetFile, and_(AssetFileVersion.file_id == AssetFile.id,
                                        AssetFileVersion.version == AssetFile.current_version,
                                        AssetFileVersion.tenant_id == AssetFile.tenant_id)
                    ).where(
                        AssetFileVersion.tenant_id == user.tenant_id,
                        AssetFileVersion.file_id.in_(file_ids),
                    )
                )
            ).all()
        )
        ver_map = {(v.file_id, v.version): v for v in versions}
        return [(f, ver_map.get((f.id, f.current_version))) for f in files]

    async def get_detail(
        self,
        user: Principal,
        file_id: str,
    ) -> tuple[AssetFile, list[AssetFileVersion], list[AssetFileGrant]]:
        file_row = await self._get_file_in_tenant(user.tenant_id, file_id)
        if file_row is None:
            raise FileServiceError("NOT_FOUND", "文件不存在或不可访问。", 404)
        await self._authorize_file_action(
            user,
            file_row,
            action="file:read",
            agent_chain=DEFAULT_FILE_CHAIN,
            require_published=False,
        )
        versions = list(
            (
                await self.db.scalars(
                    select(AssetFileVersion)
                    .where(
                        AssetFileVersion.tenant_id == user.tenant_id,
                        AssetFileVersion.file_id == file_row.id,
                    )
                    .order_by(AssetFileVersion.version.desc())
                )
            ).all()
        )
        grants = list(
            (
                await self.db.scalars(
                    select(AssetFileGrant).where(AssetFileGrant.file_id == file_row.id)
                )
            ).all()
        )
        return file_row, versions, grants if (file_row.owner_id == user.user_id or _has_admin_override(user)) else [g for g in grants if g.user_id == user.user_id]

    async def update_status(self, user: Principal, file_id: str, status: str) -> AssetFile:
        if status not in VALID_STATUSES:
            raise FileServiceError("INVALID_STATUS", "无效状态。", 422)
        file_row = await self._get_file_in_tenant(user.tenant_id, file_id, for_update=True)
        if file_row is None:
            raise FileServiceError("NOT_FOUND", "文件不存在或不可访问。", 404)
        _check_can_manage(user, file_row)
        await self._check_knowledge_owner(user, file_row)
        file_row.status = status
        await self.db.flush()
        return file_row

    async def grant_access(
        self,
        user: Principal,
        file_id: str,
        target_user_id: str,
        action: str,
    ) -> AssetFileGrant:
        if action not in GRANTABLE_ACTIONS:
            raise FileServiceError("INVALID_ACTION", "不支持的授权动作。", 422)
        file_row = await self._get_file_in_tenant(user.tenant_id, file_id)
        if file_row is None:
            raise FileServiceError("NOT_FOUND", "文件不存在或不可访问。", 404)
        _check_can_manage(user, file_row)
        if await self._check_knowledge_owner(user, file_row):
            raise FileServiceError("KNOWLEDGE_MANAGED", "请在知识库中管理文档访问权限。", 409)

        # 严禁跨租户授权
        target = await self.db.scalar(
            select(User).where(
                User.id == target_user_id,
                User.tenant_id == user.tenant_id,
                User.is_active.is_(True),
            )
        )
        if target is None:
            raise FileServiceError("TARGET_NOT_FOUND", "目标用户不存在或不在当前租户。", 404)

        existing = await self.db.scalar(
            select(AssetFileGrant).where(
                AssetFileGrant.file_id == file_row.id,
                AssetFileGrant.user_id == target.id,
                AssetFileGrant.action == action,
            )
        )
        if existing:
            return existing

        grant = AssetFileGrant(
            file_id=file_row.id,
            user_id=target.id,
            action=action,
            granted_by=user.user_id,
        )
        self.db.add(grant)
        await self.db.flush()
        return grant

    async def open_download(
        self,
        user: Principal,
        file_id: str,
        version: int | None = None,
        require_published: bool = False,
    ) -> FileStreamHandle:
        file_row = await self._get_file_in_tenant(user.tenant_id, file_id)
        if file_row is None:
            raise FileServiceError("NOT_FOUND", "文件不存在或不可访问。", 404)

        await self._authorize_file_action(
            user,
            file_row,
            action="file:read",
            agent_chain=DEFAULT_FILE_CHAIN,
            require_published=require_published,
        )

        target_ver = version if version is not None else file_row.current_version
        version_row = await self.db.scalar(
            select(AssetFileVersion).where(
                AssetFileVersion.tenant_id == user.tenant_id,
                AssetFileVersion.file_id == file_row.id,
                AssetFileVersion.version == target_ver,
            )
        )
        if version_row is None:
            raise FileServiceError("VERSION_NOT_FOUND", "指定版本不存在。", 404)

        metadata = version_row.metadata_json or {}
        store = self.store
        if metadata.get("object_backend") == "coding_minio":
            store = get_coding_object_store()
            if (metadata.get("artifact_kind") not in FORMATS or version_row.bucket != store.bucket):
                raise FileServiceError("STORAGE_MISMATCH", "制品存储位置无效。", 503)
        chunks = store.iter_bytes(version_row.object_key)
        return FileStreamHandle(file=file_row, version=version_row, chunks=chunks)

    async def bind_to_task(
        self,
        user: Principal,
        run_id: str,
        file_id: str,
        version: int | None = None,
        agent_chain: tuple[str, ...] = DEFAULT_BIND_CHAIN,
    ) -> TaskFileBinding:
        run = await self.db.scalar(
            select(StudioRun).where(
                StudioRun.id == run_id,
                StudioRun.tenant == user.tenant_id,
            ).with_for_update()
        )
        if run is None or run.doc.get("deleted"):
            raise FileServiceError("RUN_NOT_FOUND", "目标任务不存在或不可访问。", 404)
        if run.owner != user.user_id and not _has_admin_override(user):
            raise FileServiceError("TASK_OWNER_DENIED", "不能向他人任务绑定文件。", 403)

        if (run.doc.get("state") or {}).get("job_status") in {"queued", "running", "recovering", "cancelling", "completed", "partial"}:
            raise FileServiceError("BINDINGS_FROZEN", "执行中的任务附件已冻结。", 409)

        file_row = await self._get_file_in_tenant(user.tenant_id, file_id)
        if file_row is None:
            raise FileServiceError("NOT_VISIBLE", "文件不存在或不可访问。", 404)

        if file_row.project_id in CODING_PROJECTS:
            raise FileServiceError("CODING_ARTIFACT_MANAGED", "编码制品只供预览与下载。", 409)
        # 绑定时强制校验 file:bind + published 状态 + 合法委派链
        await self._authorize_file_action(
            user,
            file_row,
            action="file:bind",
            agent_chain=agent_chain,
            require_published=True,
        )

        pinned = version if version is not None else file_row.current_version
        version_row = await self.db.scalar(
            select(AssetFileVersion).where(
                AssetFileVersion.tenant_id == user.tenant_id,
                AssetFileVersion.file_id == file_row.id,
                AssetFileVersion.version == pinned,
            )
        )
        if version_row is None:
            raise FileServiceError("VERSION_NOT_FOUND", "指定的文件版本不存在。", 404)

        existing = await self.db.scalar(
            select(TaskFileBinding).where(
                TaskFileBinding.run_id == run_id,
                TaskFileBinding.file_id == file_row.id,
            )
        )
        if existing:
            existing.pinned_version = pinned
            existing.agent_chain = list(agent_chain)
            await self.db.flush()
            return existing

        binding = TaskFileBinding(
            run_id=run_id,
            file_id=file_row.id,
            tenant_id=user.tenant_id,
            project_id=file_row.project_id,
            owner_id=run.owner,
            pinned_version=pinned,
            agent_chain=list(agent_chain),
        )
        self.db.add(binding)
        await self.db.flush()
        return binding

    async def list_bindings(self, user: Principal, run_id: str) -> list[dict]:
        run = await self.db.scalar(
            select(StudioRun).where(
                StudioRun.id == run_id,
                StudioRun.tenant == user.tenant_id,
            )
        )
        if run is None or run.doc.get("deleted"):
            raise FileServiceError("RUN_NOT_FOUND", "目标任务不存在或不可访问。", 404)
        if run.owner != user.user_id and not _has_admin_override(user):
            raise FileServiceError("TASK_OWNER_DENIED", "无权查看他人任务附件。", 403)

        rows = list(
            (
                await self.db.scalars(
                    select(TaskFileBinding).where(
                        TaskFileBinding.run_id == run_id,
                        TaskFileBinding.tenant_id == user.tenant_id,
                    )
                )
            ).all()
        )
        result = []
        for binding in rows:
            file_row = await self._get_file_in_tenant(user.tenant_id, binding.file_id)
            if file_row is None:
                raise FileServiceError("NOT_VISIBLE", "绑定文件已不可访问。", 404)
            await self._authorize_file_action(user, file_row, "file:read", DEFAULT_FILE_CHAIN,
                                              require_published=False)
            version_row = await self.db.scalar(
                select(AssetFileVersion).where(
                    AssetFileVersion.file_id == binding.file_id,
                    AssetFileVersion.version == binding.pinned_version,
                    AssetFileVersion.tenant_id == user.tenant_id,
                )
            )
            result.append(
                {
                    "run_id": binding.run_id,
                    "file_id": binding.file_id,
                    "project_id": binding.project_id,
                    "pinned_version": binding.pinned_version,
                    "latest_version": file_row.current_version if file_row else None,
                    "version_drift": bool(file_row and file_row.current_version != binding.pinned_version),
                    "filename": file_row.filename if file_row else None,
                    "media_kind": file_row.media_kind if file_row else None,
                    "status": file_row.status if file_row else None,
                    "sha256": version_row.sha256 if version_row else None,
                    "size_bytes": version_row.size_bytes if version_row else None,
                    "metadata": version_row.metadata_json if version_row else {},
                    "agent_chain": binding.agent_chain,
                    "bound_at": binding.bound_at.isoformat() if binding.bound_at else None,
                }
            )
        return result

    async def load_bound_attachments_for_sandbox(
        self,
        user: Principal,
        run_id: str,
        agent_chain: tuple[str, ...] = DEFAULT_SANDBOX_CHAIN,
    ) -> list[SandboxAttachment]:
        """执行时对每个已绑定文件重新鉴权（防止 TOCTOU），并校验 SHA-256。"""
        run = await self.db.scalar(
            select(StudioRun).where(
                StudioRun.id == run_id,
                StudioRun.tenant == user.tenant_id,
            )
        )
        if run is None or run.doc.get("deleted"):
            raise FileServiceError("RUN_NOT_FOUND", "目标任务不存在或不可访问。", 404)
        if run.owner != user.user_id and not _has_admin_override(user):
            raise FileServiceError("TASK_OWNER_DENIED", "不能以他人身份运行沙箱任务。", 403)

        bindings = list(
            (
                await self.db.scalars(
                    select(TaskFileBinding).where(
                        TaskFileBinding.run_id == run_id,
                        TaskFileBinding.tenant_id == user.tenant_id,
                    )
                )
            ).all()
        )
        if not bindings:
            raise FileServiceError("NO_BOUND_FILES", "该任务尚未绑定任何文件附件。", 422)

        attachments: list[SandboxAttachment] = []
        for binding in bindings:
            if binding.owner_id != user.user_id and not _has_admin_override(user):
                raise FileServiceError("TASK_OWNER_DENIED", "绑定操作人与当前用户不一致。", 403)

            file_row = await self._get_file_in_tenant(user.tenant_id, binding.file_id)
            if file_row is None:
                raise FileServiceError("NOT_VISIBLE", "绑定文件已不可见。", 404)

            if file_row.project_id != binding.project_id:
                raise FileServiceError("PROJECT_DENIED", "文件所属项目已变更，拒绝送入沙箱。", 403)

            # 执行前二次鉴权：若绑定后被撤回发布或移出 ACL，此处直接拒绝，绝不启动沙箱
            await self._authorize_file_action(
                user,
                file_row,
                action="file:sandbox",
                agent_chain=agent_chain,
                require_published=True,
            )

            version_row = await self.db.scalar(
                select(AssetFileVersion).where(
                    AssetFileVersion.file_id == binding.file_id,
                    AssetFileVersion.version == binding.pinned_version,
                    AssetFileVersion.tenant_id == user.tenant_id,
                )
            )
            if version_row is None:
                raise FileServiceError("VERSION_NOT_FOUND", "锁定的文件版本已不存在。", 404)

            payload = await asyncio.to_thread(self.store.read_bytes, version_row.object_key)
            actual_sha = hashlib.sha256(payload).hexdigest()
            if actual_sha != version_row.sha256:
                raise FileServiceError(
                    "INTEGRITY_CHECK_FAILED",
                    f"文件 {file_row.filename} v{binding.pinned_version} 内容哈希校验失败，已阻止进入沙箱。",
                    502,
                )

            attachments.append(
                SandboxAttachment(
                    file_id=file_row.id,
                    version=binding.pinned_version,
                    filename=file_row.filename,
                    media_kind=file_row.media_kind,
                    mime_type=version_row.mime_type,
                    sha256=actual_sha,
                    data=payload,
                    metadata=dict(version_row.metadata_json or {}),
                )
            )
        return attachments
