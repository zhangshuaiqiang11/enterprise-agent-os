"""Persist sandbox lifecycle events into the platform ledger."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

import logging

from packages.database.models import SandboxInstance
from packages.database.session import SessionLocal

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def record_created(
    *,
    sandbox_id: str,
    tenant_id: str,
    owner_id: str,
    kind: str,
    name: str,
    image: str | None = None,
    cpu: str | None = None,
    memory: str | None = None,
    ttl_seconds: int | None = None,
    source_ref: str | None = None,
    metadata: dict | None = None,
) -> str:
    expires_at = _now() + timedelta(seconds=ttl_seconds) if ttl_seconds else None
    async with SessionLocal.begin() as db:
        existing = await db.scalar(select(SandboxInstance).where(SandboxInstance.sandbox_id == sandbox_id))
        if existing:
            existing.status = "running"
            existing.live_state = "Running"
            existing.expires_at = expires_at or existing.expires_at
            existing.updated_at = _now()
            existing.orphan = False
            if name:
                existing.name = name
            if kind:
                existing.kind = kind
            if image:
                existing.image = image
            if cpu:
                existing.cpu = cpu
            if memory:
                existing.memory = memory
            if ttl_seconds:
                existing.ttl_seconds = ttl_seconds
            if tenant_id:
                existing.tenant_id = tenant_id
            if owner_id:
                existing.owner_id = owner_id
            if metadata:
                existing.metadata_json = {**(existing.metadata_json or {}), **metadata}
            return existing.id
        row = SandboxInstance(
            id=uuid4().hex,
            sandbox_id=sandbox_id,
            tenant_id=tenant_id,
            owner_id=owner_id,
            kind=kind,
            name=name,
            status="running",
            image=image,
            cpu=cpu,
            memory=memory,
            ttl_seconds=ttl_seconds,
            source_ref=source_ref,
            live_state="Running",
            metadata_json=metadata or {},
            expires_at=expires_at,
        )
        db.add(row)
        await db.flush()
        return row.id


async def record_destroyed(sandbox_id: str | None, *, status: str = "terminated") -> None:
    if not sandbox_id:
        return
    async with SessionLocal.begin() as db:
        row = await db.scalar(select(SandboxInstance).where(SandboxInstance.sandbox_id == sandbox_id))
        if row is None:
            return
        row.status = status
        row.live_state = "Terminated"
        row.destroyed_at = _now()
        row.updated_at = _now()


async def record_failed(sandbox_id: str | None, *, source_ref: str | None = None) -> None:
    if sandbox_id:
        await record_destroyed(sandbox_id, status="failed")
        return
    if not source_ref:
        return
    async with SessionLocal.begin() as db:
        row = await db.scalar(
            select(SandboxInstance)
            .where(SandboxInstance.source_ref == source_ref, SandboxInstance.status == "pending")
            .order_by(SandboxInstance.created_at.desc())
        )
        if row:
            row.status = "failed"
            row.updated_at = _now()


async def safe_created(**kwargs) -> None:
    try:
        await record_created(**kwargs)
    except Exception as exc:
        log.warning("sandbox ledger create skipped cause=%s", type(exc).__name__)


async def safe_destroyed(sandbox_id: str | None, *, status: str = "terminated") -> None:
    try:
        await record_destroyed(sandbox_id, status=status)
    except Exception as exc:
        log.warning("sandbox ledger destroy skipped cause=%s", type(exc).__name__)
