"""Execute one validated analytical request and commit its audit before releasing results."""
import asyncio
import time
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from packages.data_sources.models import DataSource, QueryEvent
from packages.data_sources.query_plan import Query, Rejected, compile_query, parse
from packages.data_sources.service import authorized_source_ids
from packages.database.session import build_database_url
from packages.services.user_service import Principal, UserService

MAX_COST = 10_000
TIMEOUT_MS = 1500
# Never borrow the catalog session: it must retain its authorization lock and audit access.
reader_engine = create_async_engine(
    build_database_url(), pool_size=3, max_overflow=0, pool_timeout=1,
    hide_parameters=True, connect_args={"connect_timeout": 3},
)

# Check effective privileges, including inherited grants. The login itself writes
# catalog events, so it must never be used to execute the analytical SELECT.
_CHECK = text("""
SELECT current_user = :expected AND current_setting('transaction_read_only') = 'on'
 AND NOT (r.rolcanlogin OR r.rolsuper OR r.rolbypassrls OR r.rolcreatedb OR r.rolcreaterole
          OR r.rolreplication OR r.rolinherit)
 AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members WHERE member = r.oid)
 AND NOT has_schema_privilege('iam', 'CREATE')
 AND NOT EXISTS (
   SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'iam' AND c.relkind IN ('r','v','m','p','f')
   AND (has_table_privilege(c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
        OR has_any_column_privilege(c.oid, 'INSERT,UPDATE,REFERENCES')))
 AND NOT EXISTS (
   SELECT 1 FROM information_schema.columns
   WHERE table_schema = 'iam' AND NOT (
      (table_name = 'quotes' AND column_name IN ('id','tenant_id','status','title','price_cents'))
      OR (table_name = 'quote_grants' AND column_name IN ('quote_id','user_id','action'))
      OR (table_name = 'asset_files' AND column_name IN ('tenant_id','owner_id','status','media_kind'))))
FROM pg_catalog.pg_roles r WHERE r.rolname = current_user
""")


async def set_reader(conn):
    await conn.execute(text("SET TRANSACTION READ ONLY"))
    await conn.execute(text("SET LOCAL search_path = pg_catalog"))
    await conn.execute(text(f"SET LOCAL statement_timeout = {TIMEOUT_MS}"))
    await conn.execute(text("SET LOCAL lock_timeout = '300ms'"))
    oid = await conn.scalar(text("SELECT oid FROM pg_database WHERE datname=current_database()"))
    role = f"ea_query_{int(oid)}"
    await conn.execute(text(f"SET LOCAL ROLE {role}"))
    if not await conn.scalar(_CHECK, {"expected": role}):
        raise Rejected("reader_unsafe", "查询角色权限异常，已停止读取", 503)


async def execute(query: Query, metrics: dict) -> dict:
    async with reader_engine.connect() as conn, conn.begin():
        await set_reader(conn)
        plan = await conn.scalar(text("EXPLAIN (FORMAT JSON) " + query.sql), query.params)
        cost = plan[0]["Plan"]["Total Cost"]
        metrics["estimated_cost"] = cost
        if cost > MAX_COST:
            raise Rejected("cost_budget", "预计查询成本超出预算，请缩小查询范围")
        rows = (await conn.execute(text(query.sql), query.params)).all()
    limit = query.params["fetch"] - 1
    data = [[str(v) if isinstance(v, Decimal) else v for v in row] for row in rows[:limit]]
    metrics.update(rows=len(data), truncated=len(rows) > limit)
    return {"rows": data, "columns": query.columns, "sql": query.sql,
            "scope": query.scope, "truncated": metrics["truncated"]}


async def _source(db, user, source_id):
    # Both discovery and revocation acquire FOR UPDATE on this row. Re-read the
    # grant in a second READ COMMITTED statement after any wait for that lock.
    stmt = select(DataSource).where(
        DataSource.id == source_id, DataSource.tenant_id == user.tenant_id,
        DataSource.kind == "postgresql", DataSource.connection_ref == "platform",
        DataSource.status == "ready",
    ).with_for_update(read=True).execution_options(populate_existing=True)
    source = await db.scalar(stmt)
    if not source or source_id not in await authorized_source_ids(db, user, kind="postgresql"):
        raise Rejected("source_denied", "数据源未就绪或无权查询", 404)
    return source


async def ask(db: AsyncSession, user: Principal, source_id: str, question: str):
    started = time.perf_counter()
    trace_id = uuid4().hex
    metrics = {}
    failure = None
    try:
        async with asyncio.timeout(5):
            source = await _source(db, user, source_id)
            plan = parse(question)
            metrics["metric"] = plan.metric.value
            query = compile_query(plan, source.schema_snapshot, user)
            result = await execute(query, metrics)
            try:
                current = await UserService(db).get_principal(user.user_id)
            except HTTPException:
                raise Rejected("actor_disabled", "账号已不可用", 403) from None
            if current.tenant_id != user.tenant_id:
                raise Rejected("tenant_changed", "当前租户已变更", 403)
            compile_query(plan, source.schema_snapshot, current)
    except Rejected as exc:
        failure = exc
    except (TimeoutError, SQLAlchemyError, OSError) as exc:
        # A cancelled catalog statement can leave the writer transaction aborted.
        await db.rollback()
        timeout = isinstance(exc, TimeoutError) or getattr(getattr(exc, "orig", None), "sqlstate", None) in {"57014", "55P03"}
        failure = (Rejected("timeout", "查询超时，请稍后重试", 504) if timeout else
                   Rejected("database_error", "查询服务不可用，请检查只读角色与数据源", 503))
    metrics["duration_ms"] = round((time.perf_counter() - started) * 1000)
    db.add(QueryEvent(id=trace_id, tenant_id=user.tenant_id, actor_id=user.user_id,
                      source_id=source_id, outcome=failure.code if failure else "ok", metrics=metrics))
    try:
        async with asyncio.timeout(2):
            await db.execute(text("SET LOCAL lock_timeout = '300ms'"))
            await db.execute(text("SET LOCAL statement_timeout = '1s'"))
            await db.commit()
    except (TimeoutError, SQLAlchemyError, OSError):
        await db.rollback()
        raise HTTPException(503, "审计写入失败，未返回查询结果") from None
    if failure:
        raise HTTPException(failure.status, f"{failure}（审计 ID {trace_id}）")
    return {**result, "trace_id": trace_id, "duration_ms": metrics["duration_ms"]}
