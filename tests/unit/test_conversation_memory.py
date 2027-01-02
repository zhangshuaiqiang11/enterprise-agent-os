"""会话记忆、长对话找回和隔离戳。"""

from types import SimpleNamespace

import pytest

from packages.orchestration.chat_routing import next_chat_task, route_chat
from packages.orchestration.context_compaction import compact_history
from packages.orchestration.conversation_memory import (
    bind_memory,
    build_memory,
    is_analysis_progress,
    permission_digest,
    session_notes,
)
from packages.orchestration.intent import stream_metrics


def _user(**overrides):
    data = dict(user_id="u1", username="advisor", tenant_id="shenzhen",
                roles=["advisor"], permissions=["quote:read", "agent:invoke"])
    data.update(overrides)
    return data


def test_memory_rejects_other_tenant_user_or_run():
    raw = build_memory(user_context=_user(), run_id="run-a", previous=None, history=[],
                       parsed={"intent": "quote_read", "slots": {"quote_id": "quote-001"}})
    assert bind_memory(raw, _user(), "run-a")["quote_id"] == "quote-001"
    assert bind_memory(raw, _user(tenant_id="shanghai"), "run-a") is None
    assert bind_memory(raw, _user(user_id="u2"), "run-a") is None
    assert bind_memory(raw, _user(), "run-b") is None


def test_permission_change_keeps_facts_but_marks_recheck():
    raw = build_memory(user_context=_user(), run_id="run-a", previous=None, history=[])
    changed = bind_memory(raw, _user(permissions=["agent:invoke"]), "run-a")
    assert changed["permissions_changed"] is True
    assert permission_digest(_user()) != permission_digest(_user(permissions=["agent:invoke"]))
    notes = session_notes(changed)
    assert "权限已变化" in notes


@pytest.mark.asyncio
async def test_long_history_still_recovers_quote_and_person():
    from apps.admin_api.routers import studio

    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    history = [
        {"role": "user", "content": "查询 quote-001 的对外报价"},
        {"role": "assistant", "content": "已查询", "chat_task": {"intent": "quote_read", "quote_id": "quote-001"}},
    ]
    for index in range(16):
        history.extend([
            {"role": "user", "content": f"顺便解释一下第{index}个概念"},
            {"role": "assistant", "content": "好的"},
        ])
    parsed = await studio.detect_chat_intent("价格呢", history, user)
    assert parsed["intent"] == "quote_read"
    assert parsed["slots"]["quote_id"] == "quote-001"

    person = [
        {"role": "user", "content": "李雷做过哪些AI项目？"},
        {"role": "assistant", "content": "项目记录", "chat_task": {
            "internal_knowledge": True, "subject": "李雷", "text": "李雷做过哪些AI项目？"}},
    ]
    for index in range(10):
        person.extend([
            {"role": "user", "content": "他会哪些技术？"},
            {"role": "assistant", "content": "技能摘录", "chat_task": {
                "internal_knowledge": True, "subject": "李雷", "text": "他会哪些技术？"}},
        ])
    parsed = await studio.detect_chat_intent("他主要负责什么？", person, user)
    assert parsed["capability_selection"] == {"kind": "internal_knowledge", "subject": "李雷"}


@pytest.mark.asyncio
async def test_new_chat_and_foreign_memory_cannot_reuse_quote():
    result = await route_chat("价格呢", [], None, {}, memory={"quote_id": "quote-001"})
    assert result["slots"]["quote_id"] is None


@pytest.mark.asyncio
async def test_analysis_progress_uses_same_conversation_task_only():
    assert is_analysis_progress("任务进度")
    assert not is_analysis_progress("现在什么状态")
    history = [{"role": "user", "content": "提交报价分析"},
               {"role": "assistant", "content": "已受理",
                "chat_task": {"intent": "quote_analysis", "analysis_run_id": "a" * 32}}]
    parsed = await route_chat("任务进度", history, None, {})
    assert parsed["intent"] == "quote_analysis"
    assert parsed["slots"]["analysis_run_id"] == "a" * 32
    parsed = await route_chat("任务进度", [], None, {}, memory={"analysis_run_id": "b" * 32})
    assert parsed["intent"] != "quote_analysis" or not (parsed.get("slots") or {}).get("analysis_run_id")


def test_queued_analysis_is_remembered_as_chat_task():
    task = next_chat_task({"intent": "quote_analysis"}, {"analysis_run_id": "c" * 32, "outcome": "queued"})
    assert task == {"intent": "quote_analysis", "analysis_run_id": "c" * 32}


@pytest.mark.asyncio
async def test_persisted_summary_keeps_prefix_until_window_grows():
    history = [{"role": "user", "content": "项目名雨燕，交付 HTML。" + "背景。" * 40}]
    history += [{"role": "assistant", "content": "收到"} for _ in range(12)]

    async def summarize(_transcript):
        return "用户要求用 HTML 交付项目雨燕。"

    first, metrics = await compact_history(history, summarize=summarize)
    assert metrics["mode"] == "model_summary"
    persisted = {"summary": metrics["summary"], "covered_messages": metrics["covered_messages"]}
    grown = history + [{"role": "user", "content": "继续"}, {"role": "assistant", "content": "好"}]
    second, again = await compact_history(grown, summarize=summarize, persisted=persisted)
    assert again["mode"] == "persisted_summary"
    assert second[0]["content"] == first[0]["content"]
    assert second[1:-2] == first[1:]


def test_stream_metrics_reads_deepseek_cache_fields():
    metrics = stream_metrics(0, 0.1, 0.2, 0.4, {
        "prompt_tokens": 200,
        "completion_tokens": 10,
        "prompt_cache_hit_tokens": 128,
        "prompt_cache_miss_tokens": 72,
    })
    assert metrics["cached_tokens"] == 128
    assert metrics["cache_miss_tokens"] == 72
    assert metrics["cache_hit_rate"] == 0.64
