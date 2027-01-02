"""后台配额管理：用户/租户/全局请求次数，以及 LiteLLM 与治理网关限额。"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import QuotaLimit, User
from packages.database.session import get_db
from packages.governance import litellm_admin
from packages.security.auth import get_current_user
from packages.services.iam_service import IamService
from packages.services.user_service import Principal
from packages.tooling.quota import read_search_usage, read_studio_usage, reset_user_studio_usage
from packages.tooling.quota_policy import (
    DEFAULT_REQUEST_TOKENS,
    invalidate_quota_cache,
    load_quota_rows,
    new_quota_id,
    resolve_gateway_overlay,
    resolve_request_tokens,
    resolve_search_limits,
    resolve_studio_limits,
)

router = APIRouter(prefix="/api/v1/quotas", tags=["配额管理"])


def _require_admin(user: Principal) -> None:
    if "iam:manage" not in user.permissions:
        raise HTTPException(403, "配额管理仅对租户管理员开放")


class LimitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    studio_minute: int | None = Field(default=None, ge=1, le=100000)
    studio_daily: int | None = Field(default=None, ge=1, le=1000000)
    search_minute: int | None = Field(default=None, ge=1, le=100000)
    gateway_rpm: int | None = Field(default=None, ge=1, le=100000)
    gateway_daily_micro_usd: int | None = Field(default=None, ge=1)
    request_tokens: int | None = Field(default=None, ge=64, le=1048576)


class LiteLLMKeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rpm_limit: int | None = Field(default=None, ge=1, le=100000)
    tpm_limit: int | None = Field(default=None, ge=1, le=10_000_000)
    max_parallel_requests: int | None = Field(default=None, ge=1, le=1000)
    max_budget: float | None = Field(default=None, ge=0)
    budget_duration: str | None = Field(default=None, max_length=16)


class LiteLLMModelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rpm: int | None = Field(default=None, ge=1, le=100000)
    tpm: int | None = Field(default=None, ge=1, le=10_000_000)
    max_parallel_requests: int | None = Field(default=None, ge=1, le=1000)


def _row_view(row: QuotaLimit | None) -> dict:
    if row is None:
        return {}
    return {
        "studio_minute": row.studio_minute,
        "studio_daily": row.studio_daily,
        "search_minute": row.search_minute,
        "gateway_rpm": row.gateway_rpm,
        "gateway_daily_micro_usd": row.gateway_daily_micro_usd,
        "request_tokens": row.request_tokens,
    }


async def _upsert(db: AsyncSession, *, scope: str, tenant_id: str | None, user_id: str | None,
                  body: LimitBody, actor: str) -> QuotaLimit:
    statement = select(QuotaLimit).where(QuotaLimit.scope == scope)
    if tenant_id is None:
        statement = statement.where(QuotaLimit.tenant_id.is_(None))
    else:
        statement = statement.where(QuotaLimit.tenant_id == tenant_id)
    if user_id is None:
        statement = statement.where(QuotaLimit.user_id.is_(None))
    else:
        statement = statement.where(QuotaLimit.user_id == user_id)
    row = (await db.execute(statement)).scalar_one_or_none()
    values = body.model_dump(exclude_unset=True)
    if row is None:
        row = QuotaLimit(
            id="quota-global" if scope == "global" else new_quota_id(),
            scope=scope, tenant_id=tenant_id, user_id=user_id, updated_by=actor, **values,
        )
        db.add(row)
    else:
        for key, value in values.items():
            setattr(row, key, value)
        row.updated_by = actor
    return row


@router.get("")
async def quota_overview(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    rows = await load_quota_rows(force=True)
    users = list((await db.execute(
        select(User).where(User.tenant_id == user.tenant_id).order_by(User.username)
    )).scalars())
    mapped = {(row.scope, row.tenant_id, row.user_id): row for row in rows}
    global_row = mapped.get(("global", None, None))
    tenant_row = mapped.get(("tenant", user.tenant_id, None))
    people = []
    for person in users:
        limits = resolve_studio_limits(rows, person.tenant_id, person.id)
        search = resolve_search_limits(rows, person.tenant_id, person.id)
        studio_used = await read_studio_usage(person.tenant_id, person.id)
        search_used = await read_search_usage(person.tenant_id, person.id)
        override = mapped.get(("user", person.tenant_id, person.id))
        people.append({
            "user_id": person.id,
            "username": person.username,
            "override": _row_view(override),
            "effective": {
                "studio_minute": limits.user_minute,
                "studio_daily": limits.user_daily,
                "search_minute": search.user_minute,
            },
            "used": {
                "studio_minute": studio_used["user_minute"],
                "studio_daily": studio_used["user_daily"],
                "search_minute": search_used["user_minute"],
            },
        })
    tenant_limits = resolve_studio_limits(rows, user.tenant_id, user.user_id)
    tenant_search = resolve_search_limits(rows, user.tenant_id, user.user_id)
    tenant_usage = await read_studio_usage(user.tenant_id, user.user_id)
    search_usage = await read_search_usage(user.tenant_id, user.user_id)
    gateway_rpm, gateway_daily = resolve_gateway_overlay(rows, user.tenant_id)
    litellm = {"available": False, "error": None, "keys": [], "models": [], "spend": None}
    try:
        litellm = {"available": True, "error": None, **(await litellm_admin.snapshot())}
    except HTTPException as exc:
        litellm["error"] = str(exc.detail)
    return {
        "global": {
            "configured": _row_view(global_row),
            "effective": {
                "studio_minute": tenant_limits.global_minute,
                "studio_daily": tenant_limits.global_daily,
                "search_minute": tenant_search.global_minute,
                "request_tokens": resolve_request_tokens(rows) if rows else DEFAULT_REQUEST_TOKENS,
            },
            "used": {
                "studio_minute": tenant_usage["global_minute"],
                "studio_daily": tenant_usage["global_daily"],
                "search_minute": search_usage["global_minute"],
            },
        },
        "tenant": {
            "tenant_id": user.tenant_id,
            "configured": _row_view(tenant_row),
            "effective": {
                "studio_minute": tenant_limits.tenant_minute,
                "studio_daily": tenant_limits.tenant_daily,
                "search_minute": tenant_search.tenant_minute,
                "gateway_rpm": gateway_rpm,
                "gateway_daily_micro_usd": gateway_daily,
            },
            "used": {
                "studio_minute": tenant_usage["tenant_minute"],
                "studio_daily": tenant_usage["tenant_daily"],
                "search_minute": search_usage["tenant_minute"],
            },
        },
        "users": people,
        "litellm": litellm,
        "notes": [
            "工作室日额度按 UTC 自然日计算，北京时间每天 08:00 重置。",
            "次数配额和 LiteLLM 的 RPM/TPM/金额预算是两层门，任意一层用尽都会拦住模型调用。",
            "审批、报价等确定性业务查询不走工作室模型次数配额。",
        ],
    }


@router.put("/global")
async def update_global(body: LimitBody, request: Request, user: Principal = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    row = await _upsert(db, scope="global", tenant_id=None, user_id=None, body=body, actor=user.user_id)
    IamService(db)._audit(user, "quota.global.update", "quota", row.id, body.model_dump(exclude_unset=True),
                          request.state.request_id)
    await db.commit()
    invalidate_quota_cache()
    return _row_view(row)


@router.put("/tenant")
async def update_tenant(body: LimitBody, request: Request, user: Principal = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    row = await _upsert(db, scope="tenant", tenant_id=user.tenant_id, user_id=None, body=body, actor=user.user_id)
    IamService(db)._audit(user, "quota.tenant.update", "quota", row.id, body.model_dump(exclude_unset=True),
                          request.state.request_id)
    await db.commit()
    invalidate_quota_cache()
    return _row_view(row)


@router.put("/users/{user_id}")
async def update_user(user_id: str, body: LimitBody, request: Request, user: Principal = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    target = await db.get(User, user_id)
    if target is None or target.tenant_id != user.tenant_id:
        raise HTTPException(404, "用户不存在")
    row = await _upsert(db, scope="user", tenant_id=user.tenant_id, user_id=user_id, body=body, actor=user.user_id)
    IamService(db)._audit(user, "quota.user.update", "quota", user_id, body.model_dump(exclude_unset=True),
                          request.state.request_id)
    await db.commit()
    invalidate_quota_cache()
    return _row_view(row)


@router.post("/users/{user_id}/reset")
async def reset_user(user_id: str, request: Request, user: Principal = Depends(get_current_user),
                     db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    target = await db.get(User, user_id)
    if target is None or target.tenant_id != user.tenant_id:
        raise HTTPException(404, "用户不存在")
    await reset_user_studio_usage(user.tenant_id, user_id)
    IamService(db)._audit(user, "quota.user.reset", "quota", user_id, {}, request.state.request_id)
    await db.commit()
    return {"ok": True}


@router.put("/litellm/key")
async def update_litellm_key(body: LiteLLMKeyBody, request: Request, user: Principal = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    result = await litellm_admin.update_workbench_key(body.model_dump(exclude_unset=True))
    IamService(db)._audit(user, "quota.litellm.key.update", "litellm", "workbench",
                          body.model_dump(exclude_unset=True), request.state.request_id)
    await db.commit()
    return result


@router.put("/litellm/models/{model_name}")
async def update_litellm_model(model_name: str, body: LiteLLMModelBody, request: Request,
                               user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _require_admin(user)
    result = await litellm_admin.update_model_limits(model_name, body.model_dump(exclude_unset=True))
    IamService(db)._audit(user, "quota.litellm.model.update", "litellm", model_name,
                          body.model_dump(exclude_unset=True), request.state.request_id)
    await db.commit()
    return result
