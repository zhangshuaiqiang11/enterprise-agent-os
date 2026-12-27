"""Catalog access and file access are checked independently by RAG."""

import asyncio
import logging
import math
import time
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from packages.data_sources.connectors import PROBE_ERRORS, connectors, probe
from packages.data_sources.models import DataSource, DataSourceEvent, DataSourceGrant
from packages.database.models import User
from packages.services.user_service import Principal

logger = logging.getLogger(__name__)


def _event(
    user: Principal,
    source_id: str,
    action: str,
    started: float,
    *,
    status: str = "success",
    schema: list[dict] | None = None,
    error_code: str | None = None,
) -> DataSourceEvent:
    schema = schema or []
    return DataSourceEvent(
        id=uuid4().hex,
        tenant_id=user.tenant_id,
        source_id=source_id,
        actor_id=user.user_id,
        action=action,
        status=status,
        duration_ms=max(0, round((time.perf_counter() - started) * 1000)),
        table_count=len(schema),
        column_count=sum(len(table.get("columns", [])) for table in schema),
        error_code=error_code,
        # PostgreSQL now() is the transaction start, often before a slow probe.
        created_at=func.clock_timestamp(),
    )


async def _record_failure(
    db: AsyncSession, user: Principal, source_id: str, action: str, started: float, error_code: str
) -> None:
    """Persist authorized business failures without request contents or driver messages."""
    db.add(_event(user, source_id, action, started, status="failed", error_code=error_code))
    await db.commit()


def _percentile(values: list[int], quantile: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(quantile * len(ordered)) - 1)]


def can_manage(user: Principal) -> bool:
    return "data:manage" in user.permissions


def _require_manager(user: Principal):
    if not can_manage(user):
        raise HTTPException(403, "缺少数据源管理权限")


def _visible(user: Principal):
    granted = select(DataSourceGrant.source_id).where(
        DataSourceGrant.tenant_id == user.tenant_id,
        DataSourceGrant.user_id == user.user_id,
    )
    return select(DataSource).where(
        DataSource.tenant_id == user.tenant_id,
        or_(DataSource.owner_id == user.user_id, DataSource.id.in_(granted)),
    )


def _configured(source, registry: dict) -> bool:
    connector = registry.get(source.connection_ref)
    return connector is not None and connector.kind == source.kind


async def authorized_source_ids(
    db: AsyncSession,
    user: Principal,
    *,
    kind: str | None = None,
) -> set[str]:
    stmt = (
        _visible(user)
        .with_only_columns(DataSource.id, DataSource.kind, DataSource.connection_ref)
        .where(DataSource.status == "ready")
    )
    if kind:
        stmt = stmt.where(DataSource.kind == kind)
    registry = connectors(user.tenant_id)
    return {s.id for s in await db.execute(stmt) if _configured(s, registry)}


def serialize(source: DataSource, user: Principal) -> dict:
    return {
        "id": source.id,
        "name": source.name,
        "kind": source.kind,
        "connection_ref": source.connection_ref,
        "status": source.status,
        "schema": source.schema_snapshot,
        "can_manage": can_manage(user) and source.owner_id == user.user_id,
    }


async def list_sources(db: AsyncSession, user: Principal, catalog: bool) -> dict:
    registry = connectors(user.tenant_id)
    stmt = _visible(user).order_by(DataSource.name)
    if catalog:
        stmt = stmt.where(DataSource.status == "ready")
    items = []
    for source in await db.scalars(stmt):
        item = serialize(source, user)
        if not _configured(source, registry):
            if catalog or not item["can_manage"]:
                continue
            item.update(status="failed", schema=[])
        items.append(item)
    return {"items": items, "total": len(items), "can_manage": can_manage(user)}


async def register(db: AsyncSession, user: Principal, name: str, kind: str, connection_ref: str):
    _require_manager(user)
    started = time.perf_counter()
    # Failed attempts retain only the proposed UUID, never a conflicting source's identity.
    source_id = uuid4().hex
    connector = connectors(user.tenant_id).get(connection_ref)
    if not connector or connector.kind != kind:
        await _record_failure(db, user, source_id, "register", started, "UnknownConnector")
        raise HTTPException(400, "当前租户未配置该连接")
    stmt = (
        insert(DataSource)
        .values(
            id=source_id,
            name=name,
            kind=kind,
            connection_ref=connection_ref,
            owner_id=user.user_id,
            tenant_id=user.tenant_id,
        )
        .on_conflict_do_nothing()
        .returning(DataSource)
    )
    source = await db.scalar(stmt)
    if not source:
        await _record_failure(db, user, source_id, "register", started, "DuplicateRegistration")
        raise HTTPException(409, "数据源名称或连接已注册")
    result = serialize(source, user)
    db.add(_event(user, source.id, "register", started))
    await db.commit()
    return result


async def _owned(db: AsyncSession, user: Principal, source_id: str) -> DataSource:
    _require_manager(user)
    source = await db.scalar(
        select(DataSource)
        .where(
            DataSource.tenant_id == user.tenant_id,
            DataSource.id == source_id,
            DataSource.owner_id == user.user_id,
        )
        .with_for_update()
    )
    if not source:
        raise HTTPException(404, "数据源不存在或无权管理")
    return source


async def inspect_source(db: AsyncSession, user: Principal, source_id: str, *, discover: bool):
    source = await _owned(db, user, source_id)
    started = time.perf_counter()
    action = "discover" if discover else "test"
    registry = connectors(user.tenant_id)
    try:
        if not _configured(source, registry):
            raise ValueError("unknown connector")
        schema = await asyncio.wait_for(
            asyncio.to_thread(probe, registry[source.connection_ref], source.tenant_id, discover),
            timeout=12,
        )
    except PROBE_ERRORS as exc:
        # Driver messages may contain credentials. Log the class and source ID only.
        logger.warning("Connector probe failed for %s (%s)", source_id, type(exc).__name__)
        source.status = "failed"
        source.schema_snapshot = []
        await _record_failure(db, user, source_id, action, started, type(exc).__name__)
        raise HTTPException(502, "连接或元数据读取失败，请检查服务配置与只读权限") from None
    if discover:
        source.schema_snapshot = schema
        source.status = "ready"
    elif source.status != "ready":
        source.status = "connected"
    result = serialize(source, user)
    db.add(_event(user, source_id, action, started, schema=schema if discover else []))
    await db.commit()
    return result


async def change_grant(
    db: AsyncSession, user: Principal, source_id: str, user_id: str, *, grant: bool
):
    source = await _owned(db, user, source_id)
    started = time.perf_counter()
    action = "grant" if grant else "revoke"
    if user_id == source.owner_id:
        await _record_failure(db, user, source_id, action, started, "OwnerGrantChange")
        raise HTTPException(400, "所有者已拥有权限")
    if grant:
        if not await db.scalar(
            select(User.id).where(
                User.id == user_id, User.tenant_id == user.tenant_id, User.is_active.is_(True)
            )
        ):
            await _record_failure(db, user, source_id, action, started, "InvalidRecipient")
            raise HTTPException(404, "当前租户无此有效用户")
        await db.execute(
            insert(DataSourceGrant)
            .values(
                tenant_id=user.tenant_id,
                source_id=source_id,
                user_id=user_id,
            )
            .on_conflict_do_nothing()
        )
    else:
        await db.execute(
            delete(DataSourceGrant).where(
                DataSourceGrant.tenant_id == user.tenant_id,
                DataSourceGrant.source_id == source_id,
                DataSourceGrant.user_id == user_id,
            )
        )
    db.add(_event(user, source_id, action, started))
    await db.commit()
    return {"source_id": source_id, "user_id": user_id, "granted": grant}


async def metrics(db: AsyncSession, user: Principal) -> dict:
    """Tenant-wide authorized operations, including retries, excluding access denials."""
    _require_manager(user)
    events = list(
        await db.scalars(
            select(DataSourceEvent)
            .where(DataSourceEvent.tenant_id == user.tenant_id)
            .order_by(DataSourceEvent.created_at.desc(), DataSourceEvent.id.desc())
            .limit(1000)
        )
    )
    actions = {}
    for action in ("register", "test", "discover", "grant", "revoke"):
        group = [event for event in events if event.action == action]
        durations = [event.duration_ms for event in group]
        latest_success = next((event for event in group if event.status == "success"), None)
        actions[action] = {
            "count": len(group),
            "failed": sum(event.status == "failed" for event in group),
            "p50_ms": _percentile(durations, 0.50),
            "p95_ms": _percentile(durations, 0.95),
            "latest_at": group[0].created_at.isoformat() if group and group[0].created_at else None,
            "latest_success_at": latest_success.created_at.isoformat() if latest_success else None,
            "latest_tables": latest_success.table_count if latest_success else None,
            "latest_columns": latest_success.column_count if latest_success else None,
        }
    return {"window": "latest_1000_events", "total": len(events), "actions": actions}
