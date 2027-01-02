"""Request-local model telemetry with conservative, configured-price accounting."""

from contextlib import contextmanager
from contextvars import ContextVar
import json
import math
import os
from typing import Any, Iterator
from uuid import uuid4


_CURRENT: ContextVar[list[dict[str, Any]] | None] = ContextVar("model_usage_records", default=None)


def begin_model_usage_scope() -> tuple[Any, list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    return _CURRENT.set(records), records


def end_model_usage_scope(token: Any) -> None:
    _CURRENT.reset(token)


@contextmanager
def model_usage_scope() -> Iterator[list[dict[str, Any]]]:
    """Collect model calls made in one request without sharing data across turns."""
    token, records = begin_model_usage_scope()
    try:
        yield records
    finally:
        end_model_usage_scope(token)


def _count(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value <= 1_000_000_000 else None


def _milliseconds(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if math.isfinite(number) and 0 <= number <= 86_400_000:
            return round(number, 3)
    return None


def _configured_price(alias: str | None, model: str | None) -> tuple[int, int] | None:
    try:
        configured = json.loads(os.getenv("AGENT_MODEL_POLICIES", "{}"))
    except (TypeError, ValueError):
        return None
    if not isinstance(configured, dict):
        return None
    candidates = []
    if alias and isinstance(configured.get(alias), dict):
        candidates.append(configured[alias])
    if not candidates and model:
        candidates = [item for item in configured.values()
                      if isinstance(item, dict) and item.get("model") == model]
    if len(candidates) != 1:
        return None
    policy = candidates[0]
    input_rate = policy.get("input_micro_usd_per_million")
    output_rate = policy.get("output_micro_usd_per_million")
    if any(type(value) is not int or value < 0 for value in (input_rate, output_rate)):
        return None
    return input_rate, output_rate


def record_model_usage(
    *,
    stage: str,
    model: str | None,
    usage: dict[str, Any] | None,
    elapsed_ms: float | None,
    price_alias: str | None = None,
    ttft_ms: float | None = None,
    e2e_first_token_ms: float | None = None,
    tpot_ms: float | None = None,
    error_code: str | None = None,
) -> dict[str, Any] | None:
    """Append only aggregate counters and timings; never retain prompts or answers."""
    records = _CURRENT.get()
    if records is None:
        return None
    usage = usage if isinstance(usage, dict) else {}
    input_tokens = _count(usage.get("prompt_tokens", usage.get("input_tokens")))
    output_tokens = _count(usage.get("completion_tokens", usage.get("output_tokens")))
    total_tokens = _count(usage.get("total_tokens"))
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    rates = _configured_price(price_alias, model)
    cost_micro_usd = None
    if rates is not None and input_tokens is not None and output_tokens is not None:
        input_rate, output_rate = rates
        cost_micro_usd = (input_tokens * input_rate + output_tokens * output_rate + 999_999) // 1_000_000
    row = {
        "call_id": uuid4().hex,
        "stage": stage[:64],
        "model": (model or "unknown")[:100],
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cost_micro_usd": cost_micro_usd,
        "cost_basis": "configured_token_price" if cost_micro_usd is not None else "unknown",
        "elapsed_ms": _milliseconds(elapsed_ms),
        "ttft_ms": _milliseconds(ttft_ms),
        "e2e_first_token_ms": _milliseconds(e2e_first_token_ms),
        "tpot_ms": _milliseconds(tpot_ms),
        "error_code": error_code[:64] if isinstance(error_code, str) else None,
    }
    records.append(row)
    return row


async def persist_chat_model_usage(db, user, conversation_id: str, request_id: str,
                                   records: list[dict[str, Any]], metrics: dict[str, Any] | None = None) -> int:
    """Persist one turn's model calls and aggregate response timing."""
    from packages.database.models import ModelUsageEvent

    rows = list(records)
    metrics = metrics if isinstance(metrics, dict) else {}
    elapsed = _milliseconds(metrics.get("response_total_ms"))
    e2e = _milliseconds(metrics.get("e2e_first_token_ms"))
    if elapsed is not None or e2e is not None:
        rows.append({
            "call_id": uuid4().hex,
            "stage": "chat_response",
            "model": None,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "cost_micro_usd": None,
            "cost_basis": "not_applicable",
            "elapsed_ms": elapsed,
            "ttft_ms": None,
            "e2e_first_token_ms": e2e,
            "tpot_ms": None,
            "error_code": None,
        })
    for item in rows:
        db.add(ModelUsageEvent(
            call_id=item["call_id"],
            tenant_id=user.tenant_id,
            owner_id=user.user_id,
            conversation_id=conversation_id,
            request_id=request_id,
            stage=item["stage"],
            model=item.get("model"),
            input_tokens=item.get("input_tokens"),
            output_tokens=item.get("output_tokens"),
            total_tokens=item.get("total_tokens"),
            cost_micro_usd=item.get("cost_micro_usd"),
            cost_basis=item["cost_basis"],
            elapsed_ms=item.get("elapsed_ms"),
            ttft_ms=item.get("ttft_ms"),
            e2e_first_token_ms=item.get("e2e_first_token_ms"),
            tpot_ms=item.get("tpot_ms"),
            error_code=item.get("error_code"),
        ))
    return len(rows)

