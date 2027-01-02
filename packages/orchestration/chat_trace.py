"""把一轮自由对话真正走过的步骤整理成可落库事件。没发生的步骤不写。"""

from typing import Any


SLOT_INTENTS = {
    "review",
    "web_search",
    "department_job",
    "quote_read",
    "quote_cost",
    "quote_analysis",
    "onboarding",
    "patent",
}


def _filled_slots(slots: dict[str, Any] | None) -> dict[str, Any]:
    return {
        key: value
        for key, value in (slots or {}).items()
        if value not in (None, "", [], {})
    }


def _layer_record(layer: dict[str, Any], meta: dict[str, Any], slots: dict[str, Any]) -> dict[str, Any]:
    allowed = layer.get("allowed") is not False
    return {
        "node": f"{layer.get('layer')} 校验",
        "kind": "auth.layer",
        "status": "completed" if allowed else "denied",
        "changes": {
            "layer": layer.get("layer"),
            "allowed": allowed,
            "reason": layer.get("reason"),
            "detail": layer.get("detail"),
            "tool": meta.get("tool"),
            "case_id": meta.get("case_id"),
            "quote_id": meta.get("quote_id") or slots.get("quote_id"),
        },
    }


def chat_turn_records(parsed: dict[str, Any], reply: str, meta: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    meta = meta or {}
    slots = parsed.get("slots") or {}
    layers = meta.get("auth_layers") or []
    rbac_layers = [item for item in layers if item.get("layer") == "RBAC"]
    later_layers = [item for item in layers if item.get("layer") != "RBAC"]
    rbac_denied = any(item.get("allowed") is False for item in rbac_layers) or (
        meta.get("denied_layer") == "RBAC"
    )

    records: list[dict[str, Any]] = [
        {
            "node": "入口校验",
            "kind": "auth.entry",
            "status": "completed",
            "changes": {
                "layer": "入口",
                "allowed": True,
                "reason": "ALLOW",
                "detail": "已登录，且具备 agent:invoke",
            },
        },
        {
            "node": "意图识别",
            "kind": "intent.parsed",
            "status": "completed",
            "changes": {
                "intent": parsed.get("intent"),
                "intent_label": parsed.get("label"),
                "confidence": parsed.get("confidence"),
                "reason": parsed.get("reason"),
                "suggested_route": parsed.get("suggested_route"),
                "slots": slots,
                "intent_source": parsed.get("source"),
                "intent_latency_ms": parsed.get("latency_ms"),
                "source_plan": parsed.get("source_plan"),
                "coding_plan": (parsed.get("capability_selection") or {}).get("plan"),
            },
        },
    ]

    for layer in rbac_layers:
        records.append(_layer_record(layer, meta, slots))

    if rbac_denied:
        records.append(
            {
                "node": "助手回复",
                "kind": "chat.reply",
                "status": "completed",
                "changes": {"answer": reply, **meta},
            }
        )
        return records

    filled = _filled_slots(slots)
    denied = meta.get("allowed") is False
    missing_slot = (not denied) and bool(
        meta.get("need_case")
        or meta.get("need_scope")
        or meta.get("need_quote")
        or meta.get("need_review")
        or (parsed.get("intent") in {"quote_read", "quote_cost"} and not slots.get("quote_id"))
        or (parsed.get("intent") == "department_job" and not slots.get("case_id"))
    )
    if parsed.get("intent") in SLOT_INTENTS or filled or missing_slot:
        records.append(
            {
                "node": "槽位处理",
                "kind": "slot.resolved",
                "status": "waiting" if missing_slot else "completed",
                "changes": {
                    "slots": slots,
                    "need_case": bool(meta.get("need_case")),
                    "need_scope": bool(meta.get("need_scope")),
                    "need_quote": bool(meta.get("need_quote")),
                    "need_review": bool(meta.get("need_review")),
                },
            }
        )

    if later_layers:
        for layer in later_layers:
            records.append(_layer_record(layer, meta, slots))
    elif "allowed" in meta and not meta.get("need_quote") and not rbac_layers:
        allowed = meta.get("allowed") is not False
        records.append(
            {
                "node": "权限校验",
                "kind": "auth.checked",
                "status": "completed" if allowed else "denied",
                "changes": {
                    "allowed": allowed,
                    "tool": meta.get("tool"),
                    "case_id": meta.get("case_id"),
                    "quote_id": meta.get("quote_id") or slots.get("quote_id"),
                },
            }
        )

    tool_ran = (
        bool(meta.get("tool"))
        and meta.get("allowed") is not False
        and not meta.get("need_case")
        and not meta.get("need_scope")
        and not meta.get("need_quote")
        and not meta.get("need_review")
    )
    if tool_ran:
        records.append(
            {
                "node": "调用工具",
                "kind": "tool.called",
                "status": "failed" if meta.get("outcome") == "stopped" else "completed",
                "changes": {
                    "tool": meta.get("tool"),
                    "case_id": meta.get("case_id"),
                    "quote_id": meta.get("quote_id"),
                    "outcome": meta.get("outcome"),
                    "analysis_run_id": meta.get("analysis_run_id"),
                    "review_id": meta.get("review_id"),
                    "review_decision": meta.get("review_decision"),
                    "provider": meta.get("provider"),
                    "result_count": meta.get("result_count"),
                    "error_code": meta.get("error_code"),
                },
            }
        )
        outcome = meta.get("outcome")
        step_status = "failed" if outcome == "stopped" else "completed"
        for step in meta.get("job_steps") or []:
            records.append(
                {
                    "node": str(step),
                    "kind": "job.step",
                    "status": step_status,
                    "changes": {
                        "tool": meta.get("tool"),
                        "case_id": meta.get("case_id"),
                        "outcome": outcome,
                    },
                }
            )

    if meta.get("retried"):
        records.append(
            {
                "node": "重试",
                "kind": "retry",
                "status": "completed",
                "changes": {"retried": True, "retry_count": meta.get("retry_count")},
            }
        )

    if meta.get("rag"):
        records.append(
            {
                "node": "知识检索",
                "kind": "rag.retrieved",
                "status": "completed",
                "changes": {"rag": meta.get("rag")},
            }
        )

    records.append(
        {
            "node": "助手回复",
            "kind": "chat.reply",
            "status": "completed",
            "changes": {"answer": reply, **meta},
        }
    )
    return records
