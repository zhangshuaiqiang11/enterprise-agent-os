"""会话记忆：按租户、账号、权限、会话和审批 thread 隔离后，才能给路由和模型用。"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from packages.orchestration.intent import QUOTE_ID_RE, REVIEW_ID_RE

# 长任务进度只认这些短问法，避免普通闲聊误查别人的任务。
_ANALYSIS_PROGRESS = re.compile(
    r"^(?:(?:刚才|这个|那个)(?:的)?)?(?:报价分析|分析任务|长任务|任务)"
    r"(?:现在)?(?:的)?(?:进度|状态|怎么样|好了吗|完成了吗|结果如何)?[？?。!！]*$"
    r"|^(?:任务进度|分析进度|报告好了吗)[？?。!！]*$"
)


def permission_digest(user_context: dict[str, Any] | None) -> str:
    """把当前角色和权限收成指纹。权限变了，旧记忆不能再当授权依据。"""
    context = user_context or {}
    payload = {
        "roles": sorted(str(item) for item in (context.get("roles") or [])),
        "permissions": sorted(str(item) for item in (context.get("permissions") or [])),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def bind_memory(raw: Any, user_context: dict[str, Any], run_id: str | None) -> dict[str, Any] | None:
    """只接受盖着当前租户、账号和会话编号的记忆。对不上就当没有。"""
    if not isinstance(raw, dict) or not run_id:
        return None
    if (
        raw.get("tenant_id") != user_context.get("tenant_id")
        or raw.get("owner_id") != user_context.get("user_id")
        or raw.get("run_id") != run_id
    ):
        return None
    memory = dict(raw)
    memory["permissions_changed"] = memory.get("permission_digest") != permission_digest(user_context)
    return memory


def is_analysis_progress(text: str) -> bool:
    """判断是不是在问本会话里那个长任务的进度。"""
    return bool(_ANALYSIS_PROGRESS.fullmatch((text or "").strip()))


def last_user_quote_id(history: list[dict] | None) -> str | None:
    """只从用户原话里找最近一个报价编号，助手举例不能当编号。"""
    for message in reversed(history or []):
        if message.get("role") != "user":
            continue
        ids = list(dict.fromkeys(item.lower() for item in QUOTE_ID_RE.findall(str(message.get("content") or ""))))
        if len(ids) == 1:
            return ids[0]
        if ids:
            return None
    return None


def last_user_review_id(history: list[dict] | None) -> str | None:
    """只从用户原话里找最近一个审批编号。"""
    for message in reversed(history or []):
        if message.get("role") != "user":
            continue
        ids = list(dict.fromkeys(item.lower() for item in REVIEW_ID_RE.findall(str(message.get("content") or ""))))
        if len(ids) == 1:
            return ids[0]
        if ids:
            return None
    return None


def collect_anchors(history: list[dict] | None, parsed: dict | None = None, meta: dict | None = None,
                    previous: dict | None = None) -> dict[str, Any]:
    """从本轮结果和用户原话里收集可复用锚点，不收录受控业务正文。"""
    previous = previous or {}
    parsed = parsed or {}
    meta = meta or {}
    slots = parsed.get("slots") or {}
    last_task = meta.get("chat_task") if isinstance(meta.get("chat_task"), dict) else previous.get("last_chat_task")
    quote_id = slots.get("quote_id") or meta.get("quote_id") or last_user_quote_id(history) or previous.get("quote_id")
    review_id = slots.get("review_id") or meta.get("review_id") or last_user_review_id(history) or previous.get("review_id")
    subject = None
    if isinstance(last_task, dict) and last_task.get("internal_knowledge"):
        subject = last_task.get("subject")
    subject = subject or previous.get("subject")
    analysis_run_id = meta.get("analysis_run_id") or (
        last_task.get("analysis_run_id") if isinstance(last_task, dict) else None
    ) or previous.get("analysis_run_id")
    thread_id = meta.get("review_thread_id") or previous.get("thread_id")
    return {
        "quote_id": quote_id if isinstance(quote_id, str) else None,
        "review_id": review_id if isinstance(review_id, str) else None,
        "subject": subject if isinstance(subject, str) else None,
        "analysis_run_id": analysis_run_id if isinstance(analysis_run_id, str) else None,
        "thread_id": thread_id if isinstance(thread_id, str) else None,
        "last_chat_task": last_task if isinstance(last_task, dict) else previous.get("last_chat_task"),
        "last_intent": parsed.get("intent") or previous.get("last_intent"),
    }


def build_memory(
    *,
    user_context: dict[str, Any],
    run_id: str,
    previous: dict[str, Any] | None,
    history: list[dict] | None,
    parsed: dict | None = None,
    meta: dict | None = None,
    summary: str | None = None,
    covered_messages: int | None = None,
) -> dict[str, Any]:
    """生成带隔离戳的会话记忆。摘要只服务本会话，不跨用户复用。"""
    previous = previous or {}
    anchors = collect_anchors(history, parsed, meta, previous)
    metrics = ((meta or {}).get("metrics") or {}).get("context_compaction") or {}
    return {
        "version": 1,
        "tenant_id": user_context.get("tenant_id"),
        "owner_id": user_context.get("user_id"),
        "run_id": run_id,
        "permission_digest": permission_digest(user_context),
        "summary": summary if summary is not None else metrics.get("summary") or previous.get("summary"),
        "covered_messages": (
            covered_messages if covered_messages is not None
            else metrics.get("covered_messages", previous.get("covered_messages") or 0)
        ),
        **anchors,
    }


def session_notes(memory: dict[str, Any] | None) -> str | None:
    """给模型看的本会话备忘。只列编号和摘要，不带业务金额，也不当授权。"""
    if not memory:
        return None
    lines = ["本会话备忘，只对当前登录账号和当前对话有效。里面的编号不是授权，业务结果仍要重新核验。"]
    if memory.get("permissions_changed"):
        lines.append("当前账号权限已变化，旧结果不能直接沿用。")
    if memory.get("quote_id"):
        lines.append(f"最近提到的报价编号：{memory['quote_id']}")
    if memory.get("review_id"):
        lines.append(f"最近提到的审批编号：{memory['review_id']}")
    if memory.get("analysis_run_id"):
        lines.append(f"最近提交的报价分析任务：{memory['analysis_run_id']}")
    if memory.get("subject"):
        lines.append(f"最近查询的人物：{memory['subject']}")
    summary = str(memory.get("summary") or "").strip()
    if summary:
        lines.append("较早对话摘要：")
        lines.append(summary[:1200])
    return "\n".join(lines) if len(lines) > 1 else None
