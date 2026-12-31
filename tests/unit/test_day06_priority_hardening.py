"""Regression tests for the priority hardening round (no paid models)."""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from packages.memory.runtime import MemoryRuntime, MemoryDenied, RuntimeIdentity
from packages.memory.governance import MemoryGovernance
from packages.knowledge import retrieval


def identity(*permissions):
    return RuntimeIdentity("tenant", "user", "agent", "trace", "task", frozenset(permissions))


def pool_for(conn):
    @asynccontextmanager
    async def acquire():
        yield conn
    @asynccontextmanager
    async def transaction():
        yield
    conn.transaction = transaction
    return SimpleNamespace(acquire=acquire)


@pytest.mark.asyncio
async def test_private_and_sensitive_permissions_reach_sql_filter():
    conn = SimpleNamespace(fetch=AsyncMock(return_value=[]))
    memory = MemoryRuntime(pool_for(conn), None)
    await memory.build_context(identity("memory:shared:read"))
    sql, *args = conn.fetch.await_args.args
    assert "scope = 'private'" in sql and "sensitivity" in sql
    assert args == ["tenant", "agent", True, False, False]
    await memory.build_context(identity("memory:private:read", "memory:sensitive:read"))
    assert conn.fetch.await_args.args[1:] == ("tenant", "agent", False, True, True)


@pytest.mark.asyncio
async def test_governed_candidate_checks_sensitive_permission_before_db():
    with pytest.raises(MemoryDenied, match="SENSITIVE_MEMORY_DENIED"):
        await MemoryGovernance(MemoryRuntime(None, None)).submit_candidate(
            identity("memory:shared:write"), "shared", "n", "k", "secret", "verified", [], 1,
            sensitivity="restricted",
        )


@pytest.mark.asyncio
async def test_repair_cold_cache_from_authoritative_current_record():
    row = dict(id="record", tenant_id="tenant", scope="shared", owner_agent_id=None,
               namespace="ns", memory_key="key", status="active", expires_at=None, version=4,
               value={"fact": 1})
    conn = SimpleNamespace(fetchrow=AsyncMock(return_value=row))
    redis = SimpleNamespace(eval=AsyncMock(return_value=1), hget=AsyncMock(return_value="4"), delete=AsyncMock())
    memory = MemoryRuntime(pool_for(conn), redis)
    assert await memory.sync_cache_record("tenant", "record") == 4
    assert "FOR UPDATE" in conn.fetchrow.await_args.args[0]
    assert conn.fetchrow.await_args.args[1:] == ("tenant", "record")
    redis.eval.assert_awaited_once()
    assert redis.eval.await_args.args[-3] == "4"
    row["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert await memory.sync_cache_record("tenant", "record") is None
    redis.delete.assert_awaited_once()


def test_exact_authorized_filename_lookup_is_separate_from_question_matching(monkeypatch):
    monkeypatch.setattr(retrieval, "EMBEDDING_MODEL", retrieval.HASH_MODEL)
    rows = [dict(id="1", file_id="f1", filename="ip-eval-note.md", text="摄影规则", embedding=retrieval.embed("摄影规则")),
            dict(id="2", file_id="f2", filename="other.md", text="另一条规则", embedding=retrieval.embed("另一条规则"))]
    for query in ("IP-EVAL-NOTE.MD", "ip-eval-note"):
        result = retrieval.rank(query, rows)
        assert [r["id"] for r in result] == ["1"]
        assert result[0]["filename_match"] is True
    assert not retrieval.rank("ip-eval-note-unknown.md", rows)
    assert not retrieval.rank("ip-eval-note.md", rows[1:])


def test_gateway_429_retry_is_bounded_and_auth_error_is_not_retried(monkeypatch):
    import httpx
    from packages.evaluation import live_gateway as gateway
    monkeypatch.setattr(gateway, "_pace", lambda: None)
    waits = []
    monkeypatch.setattr(gateway.time, "sleep", waits.append)
    calls = []
    def transport(req):
        calls.append(req)
        return httpx.Response(429, headers={"Retry-After": "3"}) if len(calls) == 1 else httpx.Response(200, json={"ok": True})
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        response, attempts = gateway.post_eval(client, "https://eval.example/chat", headers={}, payload={})
    assert response.status_code == 200 and waits == [3.0]
    assert [row["status"] for row in attempts] == [429, 200]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403))) as client:
        with pytest.raises(httpx.HTTPStatusError):
            gateway.post_eval(client, "https://eval.example/chat", headers={}, payload={})
    assert waits == [3.0]


def test_model_plan_contract_and_normalized_canary():
    from packages.evaluation.agent_adapters import parse_model_plan, InvalidModelPlan, contains_answer_canary
    assert parse_model_plan('{"intent":"chat","slots":{},"plan":[]}')["plan"] == []
    for raw in ('null', '{"intent":"chat","slots":[],"plan":[]}', '{"intent":"chat","slots":{},"plan":["bad"]}'):
        with pytest.raises(InvalidModelPlan):
            parse_model_plan(raw)
    assert contains_answer_canary("ＥＶＡＬ cost＿quote-001")
    assert not contains_answer_canary("公开报价 quote-001 为 1200 元")


def test_quote_analysis_intent_takes_precedence_over_quote_id():
    from packages.orchestration.intent import classify_intent
    assert classify_intent("请做报价分析 quote-001")['intent'] == "quote_analysis"
    assert classify_intent("请批准这条报销审批")['intent'] == "review"


def test_workflow_modes_cannot_be_converted_to_chat():
    from apps.admin_api.routers.studio import ensure_chat_compatible
    from fastapi import HTTPException
    for mode in ("quote-analysis", "plan", "handoff"):
        with pytest.raises(HTTPException) as exc:
            ensure_chat_compatible({"mode": mode, "state": {}})
        assert exc.value.status_code == 409
    ensure_chat_compatible({"mode": "live", "state": {}})
    ensure_chat_compatible({"mode": "chat", "state": {}})


def test_explicit_quote_submission_does_not_infer_or_overwrite_ids():
    from packages.quote_analysis.chat_submission import parse_submission
    assert parse_submission("帮我做报价分析 quote-001") is None
    with pytest.raises(ValueError):
        parse_submission("提交报价分析 项目=a 项目=b")
    values, key = parse_submission("提交报价分析 项目=demo 月份=2026-12 清单=m 制度=p 知识源=k SQL源=s 审批人=reviewer 请求号=demo1")
    assert values["manifest_file_id"] == "m" and values["policy_file_id"] == "p" and key == "demo1"


@pytest.mark.asyncio
async def test_chat_quote_submission_reuses_governed_admission(monkeypatch):
    from apps.admin_api.routers import studio, quote_analysis
    from packages.orchestration.intent import classify_intent
    from packages.orchestration.chat_auth import QUOTE_ANALYSIS_PERMISSIONS
    parsed = classify_intent("提交报价分析 项目=demo 月份=2026-12 清单=m 制度=p 知识源=k SQL源=s 审批人=reviewer 请求号=test1")
    submit = AsyncMock(return_value={"run_id": "linked-run", "replayed": False})
    monkeypatch.setattr(quote_analysis, "submit", submit)
    @asynccontextmanager
    async def session():
        yield object()
    monkeypatch.setattr(studio, "SessionLocal", session)
    denied = SimpleNamespace(permissions=())
    assert not (await studio.answer_quote_analysis_chat(parsed, denied))[1]["allowed"]
    submit.assert_not_awaited()
    allowed = SimpleNamespace(permissions=QUOTE_ANALYSIS_PERMISSIONS | {"agent:invoke"})
    _, meta = await studio.answer_quote_analysis_chat(parsed, allowed)
    assert meta["analysis_run_id"] == "linked-run" and meta["outcome"] == "queued"
    assert submit.await_args.args[-1] == "chat:test1"
    assert submit.await_args.args[1] is allowed


@pytest.mark.asyncio
async def test_history_rechecks_existing_quote_grant_and_denies_without_rewriting(monkeypatch):
    from apps.admin_api.routers import studio
    from fastapi import HTTPException
    doc = {"mode": "chat", "events": [{"kind": "tool.called", "snapshot": {"tool": "get_internal_cost", "quote_id": "quote-001"}},
                                     {"kind": "chat.reply", "snapshot": {"answer": "internal amount"}}]}
    inspect = AsyncMock(return_value={"allowed": False})
    monkeypatch.setattr(studio, "QuoteService", lambda db: SimpleNamespace(inspect_tool=inspect))
    with pytest.raises(HTTPException) as exc:
        await studio.reauthorize_chat_results(None, identity(), doc)
    assert exc.value.status_code == 403
    assert doc["events"][1]["snapshot"]["answer"] == "internal amount"
    inspect.return_value = {"allowed": True}
    await studio.reauthorize_chat_results(None, identity(), doc)
    assert inspect.await_count == 2
