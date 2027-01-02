"""Tenant-scoped model token, configured-price, and response-latency observations."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, cast, Date, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import ModelUsageEvent, StudioRun
from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services.user_service import Principal


router = APIRouter(prefix="/api/v1/observability", tags=["成本观测"])


def _require_cost_viewer(user: Principal) -> None:
    if "iam:manage" not in user.permissions:
        raise HTTPException(403, "成本观测仅对租户管理员开放")


def _base_query(user: Principal, since: datetime, conversation_id: str | None):
    statement = (
        select(ModelUsageEvent)
        .join(StudioRun, StudioRun.id == ModelUsageEvent.conversation_id)
        .where(
            ModelUsageEvent.tenant_id == user.tenant_id,
            StudioRun.tenant == user.tenant_id,
            ModelUsageEvent.created_at >= since,
            func.coalesce(StudioRun.doc.op("->>")("deleted"), "false") != "true",
        )
    )
    if conversation_id:
        statement = statement.where(ModelUsageEvent.conversation_id == conversation_id)
    return statement


def _int(value):
    return int(value or 0)


def _float(value):
    return round(float(value), 3) if value is not None else None


def _record(event: ModelUsageEvent) -> dict:
    return {
        "call_id": event.call_id,
        "conversation_id": event.conversation_id,
        "request_id": event.request_id,
        "stage": event.stage,
        "model": event.model,
        "input_tokens": event.input_tokens,
        "output_tokens": event.output_tokens,
        "total_tokens": event.total_tokens,
        "cost_micro_usd": event.cost_micro_usd,
        "cost_basis": event.cost_basis,
        "elapsed_ms": _float(event.elapsed_ms),
        "ttft_ms": _float(event.ttft_ms),
        "e2e_first_token_ms": _float(event.e2e_first_token_ms),
        "tpot_ms": _float(event.tpot_ms),
        "error_code": event.error_code,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


@router.get("/costs")
async def cost_observability(
    days: int = Query(default=7, ge=1, le=90),
    limit: int = Query(default=50, ge=1, le=200),
    conversation_id: str | None = Query(default=None, min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$"),
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _require_cost_viewer(user)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    statement = _base_query(user, since, conversation_id)
    base = statement.subquery()
    is_model = base.c.stage != "chat_response"
    summary_row = (await db.execute(select(
        func.count(distinct(base.c.conversation_id)),
        func.count(case((is_model, base.c.call_id))),
        func.coalesce(func.sum(case((is_model, base.c.input_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((is_model, base.c.output_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((is_model, base.c.total_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((is_model, base.c.cost_micro_usd), else_=0)), 0),
        func.count(case((is_model & (base.c.cost_basis == "unknown"), base.c.call_id))),
        func.avg(case((is_model, base.c.ttft_ms), else_=None)),
        func.avg(case((base.c.stage == "chat_response", base.c.e2e_first_token_ms), else_=None)),
        func.avg(case((base.c.stage == "chat_response", base.c.elapsed_ms), else_=None)),
    ))).one()

    daily_rows = (await db.execute(select(
        cast(base.c.created_at, Date).label("day"),
        func.count(case((is_model, base.c.call_id))).label("model_calls"),
        func.coalesce(func.sum(case((is_model, base.c.input_tokens), else_=0)), 0).label("input_tokens"),
        func.coalesce(func.sum(case((is_model, base.c.output_tokens), else_=0)), 0).label("output_tokens"),
        func.coalesce(func.sum(case((is_model, base.c.cost_micro_usd), else_=0)), 0).label("cost_micro_usd"),
        func.count(case((is_model & (base.c.cost_basis == "unknown"), base.c.call_id))).label("unknown_cost_calls"),
        func.avg(case((base.c.stage == "chat_response", base.c.e2e_first_token_ms), else_=None)).label("e2e_first_token_ms"),
    ).group_by(cast(base.c.created_at, Date)).order_by(cast(base.c.created_at, Date)))).all()

    stage_rows = (await db.execute(select(
        base.c.stage,
        base.c.model,
        func.count(base.c.call_id),
        func.coalesce(func.sum(base.c.input_tokens), 0),
        func.coalesce(func.sum(base.c.output_tokens), 0),
        func.coalesce(func.sum(base.c.cost_micro_usd), 0),
        func.count(case((base.c.cost_basis == "unknown", base.c.call_id))),
        func.avg(base.c.ttft_ms),
        func.avg(base.c.elapsed_ms),
        func.avg(base.c.tpot_ms),
        func.avg(base.c.e2e_first_token_ms),
    ).group_by(base.c.stage, base.c.model).order_by(base.c.stage, base.c.model))).all()

    conversation_rows = (await db.execute(select(
        base.c.conversation_id,
        func.max(base.c.created_at),
        func.count(case((is_model, base.c.call_id))),
        func.coalesce(func.sum(case((is_model, base.c.input_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((is_model, base.c.output_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((is_model, base.c.total_tokens), else_=0)), 0),
        func.coalesce(func.sum(case((is_model, base.c.cost_micro_usd), else_=0)), 0),
        func.count(case((is_model & (base.c.cost_basis == "unknown"), base.c.call_id))),
        func.max(case((base.c.stage == "chat_response", base.c.e2e_first_token_ms), else_=None)),
        func.max(case((base.c.stage == "chat_response", base.c.elapsed_ms), else_=None)),
    ).group_by(base.c.conversation_id).order_by(func.max(base.c.created_at).desc()).limit(limit))).all()

    conversation_ids = [row[0] for row in conversation_rows]
    titles = {}
    if conversation_ids:
        run_rows = (await db.execute(select(StudioRun.id, StudioRun.doc).where(
            StudioRun.tenant == user.tenant_id, StudioRun.id.in_(conversation_ids),
            func.coalesce(StudioRun.doc.op("->>")("deleted"), "false") != "true",
        ))).all()
        titles = {run_id: (doc.get("title") or "未命名对话") for run_id, doc in run_rows}

    records = (await db.scalars(statement.order_by(ModelUsageEvent.created_at.desc()).limit(500))).all()
    return {
        "window_days": days,
        "conversation_filter": conversation_id,
        "summary": {
            "conversations": _int(summary_row[0]),
            "model_calls": _int(summary_row[1]),
            "input_tokens": _int(summary_row[2]),
            "output_tokens": _int(summary_row[3]),
            "total_tokens": _int(summary_row[4]),
            "known_cost_micro_usd": _int(summary_row[5]),
            "unknown_cost_calls": _int(summary_row[6]),
            "mean_model_ttft_ms": _float(summary_row[7]),
            "mean_e2e_first_token_ms": _float(summary_row[8]),
            "mean_response_ms": _float(summary_row[9]),
        },
        "daily": [{
            "day": row[0].isoformat(), "model_calls": _int(row[1]),
            "input_tokens": _int(row[2]), "output_tokens": _int(row[3]),
            "known_cost_micro_usd": _int(row[4]), "unknown_cost_calls": _int(row[5]),
            "mean_e2e_first_token_ms": _float(row[6]),
        } for row in daily_rows],
        "stages": [{
            "stage": row[0], "model": row[1], "records": _int(row[2]),
            "input_tokens": _int(row[3]), "output_tokens": _int(row[4]),
            "known_cost_micro_usd": _int(row[5]), "unknown_cost_calls": _int(row[6]),
            "mean_ttft_ms": _float(row[7]), "mean_elapsed_ms": _float(row[8]),
            "mean_tpot_ms": _float(row[9]), "mean_e2e_first_token_ms": _float(row[10]),
        } for row in stage_rows],
        "conversations": [{
            "id": row[0], "title": titles.get(row[0], "未命名对话"),
            "last_activity": row[1].isoformat() if row[1] else None,
            "model_calls": _int(row[2]), "input_tokens": _int(row[3]),
            "output_tokens": _int(row[4]), "total_tokens": _int(row[5]),
            "known_cost_micro_usd": _int(row[6]), "unknown_cost_calls": _int(row[7]),
            "e2e_first_token_ms": _float(row[8]), "response_ms": _float(row[9]),
        } for row in conversation_rows],
        "records": [_record(item) for item in records],
    }

