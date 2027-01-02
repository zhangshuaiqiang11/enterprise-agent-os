"""Tenant-scoped sandbox inventory, ACL, recycle policy and live inspection."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import (
    CodingAppRun,
    SandboxEvent,
    SandboxGrant,
    SandboxInstance,
    SandboxPolicy,
    SandboxSecret,
    SandboxTemplate,
    User,
)
from packages.sandbox import admin_runtime
from packages.sandbox.admin_runtime import SandboxRuntimeError
from packages.sandbox.isolation import ISOLATION_SCOPE, metadata_belongs_to_tenant, run_metadata
from packages.sandbox.ledger import record_created, record_destroyed
from packages.services.user_service import ACCOUNT_DISPLAY_NAMES, Principal

GRANTABLE = (
    "sandbox:read",
    "sandbox:inspect",
    "sandbox:operate",
    "sandbox:destroy",
    "sandbox:secret",
)
ACTION_PERMISSION = {
    "read": "sandbox:read",
    "inspect": "sandbox:inspect",
    "operate": "sandbox:operate",
    "destroy": "sandbox:destroy",
    "grant": "sandbox:grant",
    "secret": "sandbox:secret",
    "admin": "sandbox:admin",
    "create": "sandbox:create",
}
LIVE_STATUS = {
    "Pending": "pending",
    "Running": "running",
    "Pausing": "paused",
    "Paused": "paused",
    "Stopping": "stopping",
    "Terminated": "terminated",
    "Failed": "failed",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _not_found() -> HTTPException:
    return HTTPException(404, "沙箱不存在或当前无权访问。")


def decide_access(
    *,
    permissions: tuple[str, ...] | list[str],
    user_id: str,
    tenant_id: str,
    instance_tenant: str,
    instance_owner: str,
    grants: set[str],
    action: str,
) -> tuple[bool, str]:
    needed = ACTION_PERMISSION[action]
    if needed not in permissions and not (action == "read" and "sandbox:inspect" in permissions):
        return False, "RBAC_DENIED"
    if instance_tenant != tenant_id:
        return False, "TENANT_DENIED"
    if "sandbox:admin" in permissions:
        return True, "ADMIN"
    if instance_owner == user_id:
        return True, "OWNER"
    if needed in grants or (action == "read" and grants):
        return True, "ACL"
    return False, "ACL_DENIED"


async def _event(
    db: AsyncSession,
    user: Principal,
    action: str,
    result: str,
    instance_id: str | None = None,
    **detail,
) -> None:
    db.add(
        SandboxEvent(
            id=uuid4().hex,
            tenant_id=user.tenant_id,
            instance_id=instance_id,
            actor_user_id=user.user_id,
            action=action,
            result=result,
            detail=detail,
        )
    )


async def _grants_for(db: AsyncSession, instance_id: str, user_id: str) -> set[str]:
    rows = (
        await db.scalars(
            select(SandboxGrant.action).where(
                SandboxGrant.instance_id == instance_id,
                SandboxGrant.user_id == user_id,
            )
        )
    ).all()
    return set(rows)


async def load_visible(
    db: AsyncSession, user: Principal, instance_id: str, action: str
) -> SandboxInstance:
    row = await db.get(SandboxInstance, instance_id)
    if row is None:
        await _event(db, user, action, "deny", instance_id, reason="MISSING")
        await db.commit()
        raise _not_found()
    grants = await _grants_for(db, row.id, user.user_id)
    allowed, reason = decide_access(
        permissions=user.permissions,
        user_id=user.user_id,
        tenant_id=user.tenant_id,
        instance_tenant=row.tenant_id,
        instance_owner=row.owner_id,
        grants=grants,
        action=action,
    )
    if not allowed:
        await _event(db, user, action, "deny", row.id, reason=reason)
        await db.commit()
        if reason == "RBAC_DENIED":
            raise HTTPException(403, "当前账号缺少这项沙箱权限。")
        raise _not_found()
    return row


def serialize_instance(row: SandboxInstance, owner_name: str | None = None) -> dict:
    return {
        "id": row.id,
        "sandbox_id": row.sandbox_id,
        "tenant_id": row.tenant_id,
        "owner_id": row.owner_id,
        "owner_name": owner_name or row.owner_id,
        "kind": row.kind,
        "name": row.name,
        "status": row.status,
        "image": row.image,
        "cpu": row.cpu,
        "memory": row.memory,
        "ttl_seconds": row.ttl_seconds,
        "source_ref": row.source_ref,
        "live_state": row.live_state,
        "orphan": row.orphan,
        "note": row.note,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "destroyed_at": row.destroyed_at.isoformat() if row.destroyed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def ensure_policy(db: AsyncSession, tenant_id: str) -> SandboxPolicy:
    policy = await db.get(SandboxPolicy, tenant_id)
    if policy:
        return policy
    policy = SandboxPolicy(tenant_id=tenant_id, auto_reclaim=True)
    db.add(policy)
    await db.flush()
    return policy


async def ensure_templates(db: AsyncSession, user: Principal) -> None:
    existing = await db.scalar(
        select(func.count()).select_from(SandboxTemplate).where(SandboxTemplate.tenant_id == user.tenant_id)
    )
    if existing:
        return
    defaults = (
        ("附件审计", "python:3.12-slim", "1", "512Mi", 300, ["sleep", "300"]),
        ("Coding 构建", "enterprise-agent-os/coding-runtime:py3.12-node22", "1", "1Gi", 420, ["sleep", "420"]),
        ("调试沙箱", "python:3.12-slim", "1", "512Mi", 600, ["sleep", "600"]),
    )
    for name, image, cpu, memory, ttl, entry in defaults:
        db.add(
            SandboxTemplate(
                id=uuid4().hex,
                tenant_id=user.tenant_id,
                name=name,
                image=image,
                cpu=cpu,
                memory=memory,
                ttl_seconds=ttl,
                network_default="deny",
                entrypoint=entry,
                created_by=user.user_id,
            )
        )


async def sync_live(db: AsyncSession, user: Principal) -> dict:
    live_error = None
    live_items: list[dict] = []
    try:
        live_items = await admin_runtime.list_live()
    except SandboxRuntimeError as exc:
        live_error = exc.message
    live_by_id = {item["sandbox_id"]: item for item in live_items}
    rows = list(
        (
            await db.scalars(select(SandboxInstance).where(SandboxInstance.tenant_id == user.tenant_id))
        ).all()
    )
    known = {
        sandbox_id
        for sandbox_id in (
            await db.scalars(select(SandboxInstance.sandbox_id).where(SandboxInstance.sandbox_id.is_not(None)))
        ).all()
        if sandbox_id
    }
    for row in rows:
        live = live_by_id.get(row.sandbox_id or "")
        if live:
            row.live_state = live["state"]
            row.status = LIVE_STATUS.get(live["state"], row.status)
            row.orphan = False
            if live.get("expires_at"):
                row.expires_at = datetime.fromisoformat(live["expires_at"].replace("Z", "+00:00"))
        elif row.status in {"running", "paused", "pending", "stopping"} and row.sandbox_id:
            row.orphan = True
            if row.expires_at and row.expires_at <= _now():
                row.status = "expired"
                row.live_state = "Terminated"
    if "sandbox:admin" in user.permissions:
        for sandbox_id, live in live_by_id.items():
            if sandbox_id in known:
                continue
            meta = live.get("metadata") or {}
            if not metadata_belongs_to_tenant(meta, user.tenant_id):
                continue
            db.add(
                SandboxInstance(
                    id=uuid4().hex,
                    sandbox_id=sandbox_id,
                    tenant_id=user.tenant_id,
                    owner_id=meta.get("owner_id") or user.user_id,
                    kind="debug",
                    name=f"未登记实例 {sandbox_id[:8]}",
                    status=LIVE_STATUS.get(live["state"], "unknown"),
                    image=live.get("image"),
                    live_state=live["state"],
                    orphan=True,
                    metadata_json=meta,
                    expires_at=datetime.fromisoformat(live["expires_at"].replace("Z", "+00:00"))
                    if live.get("expires_at")
                    else None,
                )
            )
    await db.commit()
    tenant_ids = {row.sandbox_id for row in rows if row.sandbox_id}
    live_count = sum(
        1
        for item in live_items
        if item["sandbox_id"] in tenant_ids
        or metadata_belongs_to_tenant(item.get("metadata"), user.tenant_id)
    )
    return {"live_error": live_error, "live_count": live_count}


async def list_instances(db: AsyncSession, user: Principal) -> dict:
    if "sandbox:read" not in user.permissions and "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    sync = await sync_live(db, user)
    query = select(SandboxInstance).where(SandboxInstance.tenant_id == user.tenant_id)
    if "sandbox:admin" not in user.permissions:
        granted_ids = select(SandboxGrant.instance_id).where(SandboxGrant.user_id == user.user_id)
        query = query.where(or_(SandboxInstance.owner_id == user.user_id, SandboxInstance.id.in_(granted_ids)))
    rows = list((await db.scalars(query.order_by(SandboxInstance.created_at.desc()))).all())
    owners = {
        item.id: ACCOUNT_DISPLAY_NAMES.get(item.username, item.username)
        for item in (
            await db.scalars(select(User).where(User.id.in_({row.owner_id for row in rows} or {"_"})))
        ).all()
    }
    items = [serialize_instance(row, owners.get(row.owner_id)) for row in rows]
    running = [item for item in items if item["status"] in {"running", "paused", "pending"}]
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "running": len(running),
            "expired": sum(1 for item in items if item["status"] == "expired"),
            "failed": sum(1 for item in items if item["status"] == "failed"),
            "orphan": sum(1 for item in items if item["orphan"]),
            "audit": sum(1 for item in items if item["kind"] == "audit"),
            "coding_build": sum(1 for item in items if item["kind"] == "coding_build"),
            "coding_preview": sum(1 for item in items if item["kind"] == "coding_preview"),
            "debug": sum(1 for item in items if item["kind"] == "debug"),
        },
        "opensandbox": {
            "reachable": sync["live_error"] is None,
            "live_count": sum(
                1
                for row in rows
                if row.sandbox_id and not row.orphan and row.status in {"running", "paused", "pending"}
            ),
            "error": sync["live_error"],
        },
        "isolation": {
            "scope": ISOLATION_SCOPE,
            "summary": "一次运行一台沙箱。租户和账号只决定谁能看，不共用沙箱。",
        },
    }


async def get_instance(db: AsyncSession, user: Principal, instance_id: str) -> dict:
    row = await load_visible(db, user, instance_id, "read")
    owner = await db.get(User, row.owner_id)
    payload = serialize_instance(row, ACCOUNT_DISPLAY_NAMES.get(owner.username, owner.username) if owner else None)
    grants = list(
        (
            await db.scalars(select(SandboxGrant).where(SandboxGrant.instance_id == row.id))
        ).all()
    )
    payload["grants"] = [
        {"user_id": grant.user_id, "action": grant.action, "granted_by": grant.granted_by}
        for grant in grants
    ]
    payload["secrets"] = [
        {
            "id": secret.id,
            "name": secret.name,
            "fingerprint": secret.fingerprint,
            "status": secret.status,
            "expires_at": secret.expires_at.isoformat() if secret.expires_at else None,
        }
        for secret in (
            await db.scalars(select(SandboxSecret).where(SandboxSecret.instance_id == row.id))
        ).all()
    ]
    await _event(db, user, "read", "allow", row.id)
    await db.commit()
    return payload


async def inspect_instance(db: AsyncSession, user: Principal, instance_id: str, path: str) -> dict:
    row = await load_visible(db, user, instance_id, "inspect")
    if not row.sandbox_id or row.status not in {"running", "paused"}:
        raise HTTPException(410, "该沙箱已停止，无法查看现场。")
    try:
        live = await admin_runtime.inspect_live(row.sandbox_id, path or "/workspace")
    except SandboxRuntimeError as exc:
        await _event(db, user, "inspect", "error", row.id, code=exc.code)
        await db.commit()
        raise HTTPException(exc.status_code, exc.message) from exc
    await _event(db, user, "inspect", "allow", row.id, path=path)
    await db.commit()
    return {"instance": serialize_instance(row), **live}


async def read_instance_file(db: AsyncSession, user: Principal, instance_id: str, path: str) -> dict:
    row = await load_visible(db, user, instance_id, "inspect")
    if not row.sandbox_id:
        raise HTTPException(410, "该沙箱已停止，无法查看现场。")
    try:
        payload = await admin_runtime.read_file(row.sandbox_id, path)
    except SandboxRuntimeError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    await _event(db, user, "file.read", "allow", row.id, path=path)
    await db.commit()
    return payload


async def write_instance_file(
    db: AsyncSession, user: Principal, instance_id: str, path: str, content: str
) -> dict:
    row = await load_visible(db, user, instance_id, "operate")
    if not row.sandbox_id or row.status != "running":
        raise HTTPException(410, "该沙箱当前不可写。")
    if not path.startswith("/workspace") and not path.startswith("/tmp"):
        raise HTTPException(422, "只能改 /workspace 或 /tmp 下的文件。")
    try:
        await admin_runtime.write_file(row.sandbox_id, path, content)
    except SandboxRuntimeError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    await _event(db, user, "file.write", "allow", row.id, path=path)
    await db.commit()
    return {"ok": True}


async def delete_instance_file(db: AsyncSession, user: Principal, instance_id: str, path: str) -> dict:
    row = await load_visible(db, user, instance_id, "operate")
    if not row.sandbox_id or row.status != "running":
        raise HTTPException(410, "该沙箱当前不可写。")
    try:
        await admin_runtime.delete_file(row.sandbox_id, path)
    except SandboxRuntimeError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    await _event(db, user, "file.delete", "allow", row.id, path=path)
    await db.commit()
    return {"ok": True}


async def operate_instance(db: AsyncSession, user: Principal, instance_id: str, action: str, ttl: int | None = None) -> dict:
    needed = "destroy" if action == "destroy" else "operate"
    row = await load_visible(db, user, instance_id, needed)
    if not row.sandbox_id and action != "destroy":
        raise HTTPException(410, "该沙箱没有可操作的运行实例。")
    try:
        if action == "pause":
            await admin_runtime.pause_live(row.sandbox_id)
            row.status = "paused"
        elif action == "resume":
            await admin_runtime.resume_live(row.sandbox_id)
            row.status = "running"
        elif action == "renew":
            policy = await ensure_policy(db, user.tenant_id)
            seconds = min(ttl or policy.preview_ttl_seconds, policy.max_ttl_seconds)
            expires = await admin_runtime.renew_live(row.sandbox_id, seconds)
            row.ttl_seconds = seconds
            row.expires_at = datetime.fromisoformat(expires.replace("Z", "+00:00")) if expires else _now() + timedelta(seconds=seconds)
        elif action == "destroy":
            if row.sandbox_id:
                await admin_runtime.kill_live(row.sandbox_id)
            row.status = "terminated"
            row.destroyed_at = _now()
            row.live_state = "Terminated"
            if row.kind == "coding_preview" and row.source_ref:
                run = await db.get(CodingAppRun, row.source_ref)
                if run and run.status == "running":
                    run.status = "stopped"
        else:
            raise HTTPException(422, "不支持的操作。")
    except SandboxRuntimeError as exc:
        await _event(db, user, action, "error", row.id, code=exc.code)
        await db.commit()
        raise HTTPException(exc.status_code, exc.message) from exc
    row.updated_at = _now()
    await _event(db, user, action, "allow", row.id)
    await db.commit()
    return serialize_instance(row)


async def create_debug_instance(db: AsyncSession, user: Principal, body: dict) -> dict:
    if "sandbox:create" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    policy = await ensure_policy(db, user.tenant_id)
    active_user = await db.scalar(
        select(func.count()).select_from(SandboxInstance).where(
            SandboxInstance.tenant_id == user.tenant_id,
            SandboxInstance.owner_id == user.user_id,
            SandboxInstance.status.in_(("pending", "running", "paused")),
        )
    )
    active_tenant = await db.scalar(
        select(func.count()).select_from(SandboxInstance).where(
            SandboxInstance.tenant_id == user.tenant_id,
            SandboxInstance.status.in_(("pending", "running", "paused")),
        )
    )
    if (active_user or 0) >= policy.user_concurrency or (active_tenant or 0) >= policy.tenant_concurrency:
        raise HTTPException(429, "当前沙箱数量已达上限。")
    ttl = min(int(body.get("ttl_seconds") or policy.debug_ttl_seconds), policy.max_ttl_seconds)
    image = body.get("image") or "python:3.12-slim"
    cpu = body.get("cpu") or "1"
    memory = body.get("memory") or "512Mi"
    name = (body.get("name") or "调试沙箱").strip()[:128]
    run_id = uuid4().hex
    try:
        sandbox_id = await admin_runtime.create_debug(
            image=image,
            ttl_seconds=ttl,
            cpu=cpu,
            memory=memory,
            entrypoint=["sleep", str(ttl)],
            metadata={
                **run_metadata(
                    component="sandbox-admin",
                    run_id=run_id,
                    tenant_id=user.tenant_id,
                    owner_id=user.user_id,
                ),
                # 台账同步仍用明文租户号和用户号；它们本身是 ASCII。
                "tenant_id": user.tenant_id,
                "owner_id": user.user_id,
            },
        )
    except SandboxRuntimeError as exc:
        await _event(db, user, "create", "error", None, code=exc.code)
        await db.commit()
        raise HTTPException(exc.status_code, exc.message) from exc
    instance_id = await record_created(
        sandbox_id=sandbox_id,
        tenant_id=user.tenant_id,
        owner_id=user.user_id,
        kind="debug",
        name=name,
        image=image,
        cpu=cpu,
        memory=memory,
        ttl_seconds=ttl,
        source_ref=run_id,
        metadata={"component": "sandbox-admin", "isolation": ISOLATION_SCOPE, "run_id": run_id},
    )
    await _event(db, user, "create", "allow", instance_id, sandbox_id=sandbox_id)
    await db.commit()
    row = await db.get(SandboxInstance, instance_id)
    return serialize_instance(row)


async def grant_access(db: AsyncSession, user: Principal, instance_id: str, target_user_id: str, action: str) -> dict:
    row = await load_visible(db, user, instance_id, "grant")
    if action not in GRANTABLE:
        raise HTTPException(422, "不能授予这项沙箱权限。")
    target = await db.scalar(select(User).where(User.id == target_user_id, User.tenant_id == user.tenant_id))
    if target is None:
        raise HTTPException(404, "目标账号不存在。")
    existing = await db.get(SandboxGrant, {"instance_id": row.id, "user_id": target_user_id, "action": action})
    if existing is None:
        db.add(SandboxGrant(instance_id=row.id, user_id=target_user_id, action=action, granted_by=user.user_id))
    await _event(db, user, "grant", "allow", row.id, target_user_id=target_user_id, grant_action=action)
    await db.commit()
    return {"ok": True}


async def revoke_access(db: AsyncSession, user: Principal, instance_id: str, target_user_id: str, action: str) -> dict:
    row = await load_visible(db, user, instance_id, "grant")
    existing = await db.get(SandboxGrant, {"instance_id": row.id, "user_id": target_user_id, "action": action})
    if existing:
        await db.delete(existing)
    await _event(db, user, "revoke", "allow", row.id, target_user_id=target_user_id, grant_action=action)
    await db.commit()
    return {"ok": True}


async def list_grant_users(db: AsyncSession, user: Principal) -> list[dict]:
    if "sandbox:grant" not in user.permissions and "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    users = list((await db.scalars(select(User).where(User.tenant_id == user.tenant_id).order_by(User.username))).all())
    return [
        {
            "user_id": item.id,
            "username": item.username,
            "display_name": ACCOUNT_DISPLAY_NAMES.get(item.username, item.username),
        }
        for item in users
    ]


async def get_policy(db: AsyncSession, user: Principal) -> dict:
    if "sandbox:read" not in user.permissions and "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    policy = await ensure_policy(db, user.tenant_id)
    await db.commit()
    return {
        "audit_ttl_seconds": policy.audit_ttl_seconds,
        "build_ttl_seconds": policy.build_ttl_seconds,
        "preview_ttl_seconds": policy.preview_ttl_seconds,
        "debug_ttl_seconds": policy.debug_ttl_seconds,
        "max_ttl_seconds": policy.max_ttl_seconds,
        "user_concurrency": policy.user_concurrency,
        "tenant_concurrency": policy.tenant_concurrency,
        "auto_reclaim": policy.auto_reclaim,
        "secret_ttl_seconds": policy.secret_ttl_seconds,
        "server_max_ttl_seconds": 600,
        "idle_pause_supported": False,
        "backend": "docker",
    }


async def update_policy(db: AsyncSession, user: Principal, body: dict) -> dict:
    if "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "只有沙箱管理员可以改回收策略。")
    policy = await ensure_policy(db, user.tenant_id)
    for field in (
        "audit_ttl_seconds", "build_ttl_seconds", "preview_ttl_seconds", "debug_ttl_seconds",
        "max_ttl_seconds", "user_concurrency", "tenant_concurrency", "secret_ttl_seconds",
    ):
        if field in body and body[field] is not None:
            value = int(body[field])
            if field.endswith("ttl_seconds") and not 30 <= value <= 600:
                raise HTTPException(422, "TTL 必须在 30 到 600 秒之间。")
            if field.endswith("concurrency") and not 1 <= value <= 50:
                raise HTTPException(422, "并发上限必须在 1 到 50 之间。")
            setattr(policy, field, value)
    if "auto_reclaim" in body:
        policy.auto_reclaim = bool(body["auto_reclaim"])
    policy.updated_by = user.user_id
    policy.updated_at = _now()
    await _event(db, user, "policy.update", "allow")
    await db.commit()
    return await get_policy(db, user)


async def list_templates(db: AsyncSession, user: Principal) -> list[dict]:
    if "sandbox:read" not in user.permissions and "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    await ensure_templates(db, user)
    await db.commit()
    rows = list(
        (
            await db.scalars(
                select(SandboxTemplate)
                .where(SandboxTemplate.tenant_id == user.tenant_id)
                .order_by(SandboxTemplate.created_at.desc())
            )
        ).all()
    )
    return [
        {
            "id": row.id,
            "name": row.name,
            "image": row.image,
            "cpu": row.cpu,
            "memory": row.memory,
            "ttl_seconds": row.ttl_seconds,
            "network_default": row.network_default,
            "entrypoint": row.entrypoint,
            "enabled": row.enabled,
        }
        for row in rows
    ]


async def save_template(db: AsyncSession, user: Principal, body: dict, template_id: str | None = None) -> dict:
    if "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "只有沙箱管理员可以改模板。")
    if template_id:
        row = await db.get(SandboxTemplate, template_id)
        if row is None or row.tenant_id != user.tenant_id:
            raise HTTPException(404, "模板不存在。")
    else:
        row = SandboxTemplate(id=uuid4().hex, tenant_id=user.tenant_id, created_by=user.user_id, entrypoint=["sleep", "600"])
        db.add(row)
    row.name = (body.get("name") or row.name or "未命名模板").strip()[:128]
    row.image = body.get("image") or row.image or "python:3.12-slim"
    row.cpu = body.get("cpu") or row.cpu or "1"
    row.memory = body.get("memory") or row.memory or "512Mi"
    row.ttl_seconds = min(int(body.get("ttl_seconds") or row.ttl_seconds or 600), 600)
    row.network_default = "deny"
    row.entrypoint = body.get("entrypoint") or row.entrypoint or ["sleep", str(row.ttl_seconds)]
    row.enabled = bool(body.get("enabled", True))
    await _event(db, user, "template.save", "allow", None, template_id=row.id)
    await db.commit()
    return {"id": row.id, "name": row.name}


async def delete_template(db: AsyncSession, user: Principal, template_id: str) -> dict:
    if "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "只有沙箱管理员可以改模板。")
    row = await db.get(SandboxTemplate, template_id)
    if row is None or row.tenant_id != user.tenant_id:
        raise HTTPException(404, "模板不存在。")
    await db.delete(row)
    await _event(db, user, "template.delete", "allow", None, template_id=template_id)
    await db.commit()
    return {"ok": True}


async def put_secret(db: AsyncSession, user: Principal, instance_id: str, name: str, value: str) -> dict:
    row = await load_visible(db, user, instance_id, "secret")
    if not row.sandbox_id or row.status != "running":
        raise HTTPException(410, "只能向运行中的沙箱注入凭据。")
    if not name or not value:
        raise HTTPException(422, "凭据名称和内容不能为空。")
    policy = await ensure_policy(db, user.tenant_id)
    try:
        await admin_runtime.inject_secret(row.sandbox_id, name, value)
    except SandboxRuntimeError as exc:
        await _event(db, user, "secret.put", "error", row.id, name=name, code=exc.code)
        await db.commit()
        raise HTTPException(exc.status_code, exc.message) from exc
    fingerprint = hashlib.sha256(value.encode()).hexdigest()
    secret = await db.scalar(
        select(SandboxSecret).where(SandboxSecret.instance_id == row.id, SandboxSecret.name == name)
    )
    if secret is None:
        secret = SandboxSecret(
            id=uuid4().hex,
            instance_id=row.id,
            name=name,
            fingerprint=fingerprint,
            status="active",
            created_by=user.user_id,
        )
        db.add(secret)
    else:
        secret.fingerprint = fingerprint
        secret.status = "active"
        secret.rotated_at = _now()
    secret.expires_at = _now() + timedelta(seconds=policy.secret_ttl_seconds)
    await _event(db, user, "secret.put", "allow", row.id, name=name, fingerprint=fingerprint)
    await db.commit()
    return {"name": name, "fingerprint": fingerprint, "status": "active"}


async def revoke_secret(db: AsyncSession, user: Principal, instance_id: str, name: str) -> dict:
    row = await load_visible(db, user, instance_id, "secret")
    secret = await db.scalar(
        select(SandboxSecret).where(SandboxSecret.instance_id == row.id, SandboxSecret.name == name)
    )
    if secret is None:
        raise HTTPException(404, "凭据不存在。")
    if row.sandbox_id:
        await admin_runtime.revoke_secret(row.sandbox_id, name)
    secret.status = "revoked"
    await _event(db, user, "secret.revoke", "allow", row.id, name=name)
    await db.commit()
    return {"ok": True}


async def list_events(db: AsyncSession, user: Principal) -> list[dict]:
    if "sandbox:read" not in user.permissions and "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    query = select(SandboxEvent).where(SandboxEvent.tenant_id == user.tenant_id)
    if "sandbox:admin" not in user.permissions:
        query = query.where(SandboxEvent.actor_user_id == user.user_id)
    rows = list((await db.scalars(query.order_by(SandboxEvent.created_at.desc()).limit(200))).all())
    return [
        {
            "id": row.id,
            "instance_id": row.instance_id,
            "actor_user_id": row.actor_user_id,
            "action": row.action,
            "result": row.result,
            "detail": row.detail,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


async def reclaim_expired(db: AsyncSession, user: Principal) -> dict:
    if "sandbox:admin" not in user.permissions and "sandbox:destroy" not in user.permissions:
        raise HTTPException(403, "当前账号缺少这项沙箱权限。")
    rows = list(
        (
            await db.scalars(
                select(SandboxInstance).where(
                    SandboxInstance.tenant_id == user.tenant_id,
                    SandboxInstance.status.in_(("running", "paused", "pending", "expired")),
                )
            )
        ).all()
    )
    destroyed = 0
    for row in rows:
        if "sandbox:admin" not in user.permissions and row.owner_id != user.user_id:
            continue
        due = row.status == "expired" or (row.expires_at and row.expires_at <= _now()) or row.orphan
        if not due:
            continue
        if row.sandbox_id:
            try:
                await admin_runtime.kill_live(row.sandbox_id)
            except SandboxRuntimeError:
                continue
        row.status = "terminated"
        row.destroyed_at = _now()
        row.orphan = False
        destroyed += 1
        if row.kind == "coding_preview" and row.source_ref:
            run = await db.get(CodingAppRun, row.source_ref)
            if run and run.status == "running":
                run.status = "expired"
    await _event(db, user, "reclaim", "allow", None, destroyed=destroyed)
    await db.commit()
    return {"destroyed": destroyed}


async def list_snapshots_for(db: AsyncSession, user: Principal) -> list[dict]:
    if "sandbox:admin" not in user.permissions:
        raise HTTPException(403, "只有沙箱管理员可以查看快照。")
    return await admin_runtime.list_snapshots()


async def snapshot_instance(db: AsyncSession, user: Principal, instance_id: str, name: str | None) -> dict:
    row = await load_visible(db, user, instance_id, "admin")
    if not row.sandbox_id:
        raise HTTPException(410, "该沙箱已停止。")
    try:
        snap = await admin_runtime.create_snapshot(row.sandbox_id, name)
    except SandboxRuntimeError as exc:
        raise HTTPException(exc.status_code, exc.message) from exc
    await _event(db, user, "snapshot", "allow", row.id, snapshot=snap)
    await db.commit()
    return snap
