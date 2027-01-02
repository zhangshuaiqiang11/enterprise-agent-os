"""从数据库读取配额，并在进程内短缓存。库不可用时回退到内置默认值。"""

from __future__ import annotations

import time
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select

from packages.database.models import QuotaLimit
from packages.database.session import SessionLocal

# 与历史硬编码保持一致，避免升级后突然放宽或收紧。
DEFAULT_STUDIO_GLOBAL_MINUTE = 24
DEFAULT_STUDIO_TENANT_MINUTE = 18
DEFAULT_STUDIO_USER_MINUTE = 12
DEFAULT_STUDIO_GLOBAL_DAILY = 600
DEFAULT_STUDIO_TENANT_DAILY = 360
DEFAULT_STUDIO_USER_DAILY = 120
DEFAULT_SEARCH_GLOBAL_MINUTE = 60
DEFAULT_SEARCH_TENANT_MINUTE = 30
DEFAULT_SEARCH_USER_MINUTE = 6
DEFAULT_REQUEST_TOKENS = 20000

_CACHE_TTL = 2.0
_cache: dict = {"at": 0.0, "rows": None}


@dataclass(frozen=True)
class StudioLimits:
    global_minute: int
    tenant_minute: int
    user_minute: int
    global_daily: int
    tenant_daily: int
    user_daily: int


@dataclass(frozen=True)
class SearchLimits:
    global_minute: int
    tenant_minute: int
    user_minute: int


def invalidate_quota_cache() -> None:
    _cache["at"] = 0.0
    _cache["rows"] = None


def _positive(value: int | None, fallback: int) -> int:
    return fallback if value is None or value < 1 else value


def _row_map(rows: list[QuotaLimit]) -> dict[tuple[str, str | None, str | None], QuotaLimit]:
    return {(row.scope, row.tenant_id, row.user_id): row for row in rows}


async def load_quota_rows(*, force: bool = False) -> list[QuotaLimit]:
    now = time.monotonic()
    if not force and _cache["rows"] is not None and now - _cache["at"] < _CACHE_TTL:
        return _cache["rows"]
    try:
        async with SessionLocal() as session:
            rows = list((await session.execute(select(QuotaLimit))).scalars())
    except Exception:
        # 迁移尚未执行或库暂不可用时，继续用内置默认值，避免把对话整段打死。
        rows = list(_cache["rows"] or [])
    _cache["rows"] = rows
    _cache["at"] = now
    return rows


def resolve_studio_limits(rows: list[QuotaLimit], tenant_id: str, user_id: str) -> StudioLimits:
    mapped = _row_map(rows)
    global_row = mapped.get(("global", None, None))
    tenant_row = mapped.get(("tenant", tenant_id, None))
    user_row = mapped.get(("user", tenant_id, user_id))
    return StudioLimits(
        global_minute=_positive(getattr(global_row, "studio_minute", None), DEFAULT_STUDIO_GLOBAL_MINUTE),
        tenant_minute=_positive(getattr(tenant_row, "studio_minute", None), DEFAULT_STUDIO_TENANT_MINUTE),
        user_minute=_positive(getattr(user_row, "studio_minute", None), DEFAULT_STUDIO_USER_MINUTE),
        global_daily=_positive(getattr(global_row, "studio_daily", None), DEFAULT_STUDIO_GLOBAL_DAILY),
        tenant_daily=_positive(getattr(tenant_row, "studio_daily", None), DEFAULT_STUDIO_TENANT_DAILY),
        user_daily=_positive(
            getattr(user_row, "studio_daily", None),
            DEFAULT_STUDIO_USER_DAILY,
        ),
    )


def resolve_search_limits(rows: list[QuotaLimit], tenant_id: str, user_id: str) -> SearchLimits:
    mapped = _row_map(rows)
    global_row = mapped.get(("global", None, None))
    tenant_row = mapped.get(("tenant", tenant_id, None))
    user_row = mapped.get(("user", tenant_id, user_id))
    return SearchLimits(
        global_minute=_positive(getattr(global_row, "search_minute", None), DEFAULT_SEARCH_GLOBAL_MINUTE),
        tenant_minute=_positive(getattr(tenant_row, "search_minute", None), DEFAULT_SEARCH_TENANT_MINUTE),
        user_minute=_positive(getattr(user_row, "search_minute", None), DEFAULT_SEARCH_USER_MINUTE),
    )


def resolve_request_tokens(rows: list[QuotaLimit]) -> int:
    global_row = _row_map(rows).get(("global", None, None))
    return _positive(getattr(global_row, "request_tokens", None), DEFAULT_REQUEST_TOKENS)


def resolve_gateway_overlay(rows: list[QuotaLimit], tenant_id: str) -> tuple[int | None, int | None]:
    mapped = _row_map(rows)
    tenant_row = mapped.get(("tenant", tenant_id, None))
    global_row = mapped.get(("global", None, None))
    rpm = getattr(tenant_row, "gateway_rpm", None) or getattr(global_row, "gateway_rpm", None)
    daily = getattr(tenant_row, "gateway_daily_micro_usd", None) or getattr(global_row, "gateway_daily_micro_usd", None)
    return rpm, daily


async def studio_limits(tenant_id: str, user_id: str) -> StudioLimits:
    return resolve_studio_limits(await load_quota_rows(), tenant_id, user_id)


async def search_limits(tenant_id: str, user_id: str) -> SearchLimits:
    return resolve_search_limits(await load_quota_rows(), tenant_id, user_id)


async def request_token_window() -> int:
    return resolve_request_tokens(await load_quota_rows())


def cached_request_tokens(default: int = DEFAULT_REQUEST_TOKENS) -> int:
    rows = _cache["rows"]
    if not rows:
        return default
    return resolve_request_tokens(rows)


def cached_gateway_overlay(tenant_id: str) -> tuple[int | None, int | None]:
    rows = _cache["rows"]
    if not rows:
        return None, None
    return resolve_gateway_overlay(rows, tenant_id)


def new_quota_id() -> str:
    return uuid4().hex
