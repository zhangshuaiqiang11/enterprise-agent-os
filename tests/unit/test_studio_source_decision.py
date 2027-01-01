from types import SimpleNamespace

import pytest

from packages.orchestration.source_plan import plan_sources
from packages.tooling.public_search_intent import search_slots, validate_query


@pytest.mark.parametrize("prompt,kind", [
    ("李雷", "knowledge"),
    ("李雷做过哪些AI项目？", "knowledge"),
    ("马斯克是谁？", "public"),
    ("埃隆·马斯克的公开履历", "public"),
    ("我们公司的报销制度是什么？", "knowledge"),
    ("公司最近有哪些新闻？", "knowledge"),
    ("查最近的公开报销自动化案例", "public"),
    ("根据内部报销制度起草试点方案", "draft"),
    ("根据内部报销制度，参考公开案例，给我起草试点方案", "mixed"),
    ("根据内部报销制度起草方案，不要参考公开案例", "draft"),
    ("只查数据库，统计我可见的报价总金额", "database"),
    ("统计我的文件有多少个", "database"),
    ("今天有哪些新闻？", None),
    ("行业应用与落地案例", None),
    ("查一下 review-001 的状态", None),
])
def test_source_selection(prompt, kind):
    result = plan_sources(prompt)
    assert (result.kind if result else None) == kind


def test_public_validation_cannot_export_the_current_company_reference():
    question = "公司最近有哪些新闻？"
    assert search_slots(question) is None
    with pytest.raises(ValueError):
        validate_query(question)
    assert search_slots("今天有哪些新闻？")["tool"] == "public_web_search"


def test_database_correction_preserves_the_question_but_restricts_the_source():
    previous = "李雷做过哪些AI项目？"
    decision = plan_sources("只查数据库，不查知识库", previous_question=previous)
    assert decision.kind == "database" and decision.query == previous
    assert decision.trace()["sources"] == ["database"]


def test_public_clause_can_precede_internal_sources():
    decision = plan_sources("参考公开报销自动化案例，再根据内部报销制度，起草试点方案")
    assert decision.kind == "mixed" and decision.draft
    assert decision.query == "内部报销制度"
    assert decision.public_query == "报销自动化 企业公开实施案例"


def test_database_result_values_are_not_preserved_in_chat_history(monkeypatch):
    from apps.admin_api.routers import studio

    recorded = []
    def event(run, node, kind, status, **changes):
        run.doc["state"].update(changes)
        recorded.append(dict(run.doc["state"]))

    monkeypatch.setattr(studio, "event", event)
    run = SimpleNamespace(doc={"state": {}})
    studio.write_chat_turn(run, {"intent": "governed", "source_plan": {"sources": ["database"]}}, "模拟金额 9876.54",
                           {"source": "governed", "live_result_only": True, "database_trace_id": "test-audit"})
    assert "9876.54" not in str(recorded)
    assert recorded[-1]["database_trace_id"] == "test-audit"


@pytest.mark.asyncio
async def test_source_route_keeps_people_corrections_and_public_authorization(monkeypatch):
    from apps.admin_api.routers import studio

    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    history = [{"role": "user", "content": "李雷做过哪些AI项目？"},
               {"role": "assistant", "content": "测试"}]
    parsed = await studio.detect_chat_intent("只查数据库", history, user)
    assert parsed["source_plan"]["sources"] == ["database"]
    answer, meta = await studio.reply_chat(parsed, history, user, SimpleNamespace(state=SimpleNamespace(request_id="test")))
    assert meta["error_code"] == "unsupported" and "尚未接入" in answer

    parsed = await studio.detect_chat_intent("马斯克是谁？", [], user)
    assert parsed["source_plan"]["sources"] == ["public"]
    _, meta = await studio.answer_public_search_chat(parsed, user)
    assert meta["allowed"] is False


@pytest.mark.asyncio
async def test_mixed_request_uses_independent_queries_and_keeps_useful_internal_evidence(monkeypatch):
    from apps.admin_api.routers import studio
    from packages.orchestration import internal_knowledge
    from packages.orchestration.source_execution import execute_source_plan

    queries = {}
    async def fake_internal(user, query, subject):
        queries["internal"] = query
        return "内部文件摘录 [1]", {"outcome": "completed", "lookup_state": "ready", "result_count": 1}

    async def fake_public(parsed, user):
        queries["public"] = parsed["slots"]["query"]
        assert parsed["time_zone"] == "Asia/Shanghai"
        return "Exa 限流。", {"allowed": True, "outcome": "stopped", "error_code": "SEARCH_UPSTREAM_RATE_LIMITED"}

    monkeypatch.setattr(internal_knowledge, "lookup", fake_internal)
    monkeypatch.setattr(studio, "answer_public_search_chat", fake_public)
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    prompt = "根据内部报销制度 FY-SYNTHETIC-44，参考公开案例，给我起草试点方案"
    parsed = await studio.detect_chat_intent(prompt, [], user)
    answer, meta = await execute_source_plan(user, parsed["task_text"], parsed["capability_selection"], time_zone="Asia/Shanghai")
    assert "FY-SYNTHETIC-44" in queries["internal"]
    assert queries["public"] == "报销自动化 企业公开实施案例"
    assert "内部文件摘录" in answer and "待业务确认" in answer and "Exa 限流" in answer
    assert meta["outcome"] == "partial" and meta["source_results"]["public"]["error_code"] == "SEARCH_UPSTREAM_RATE_LIMITED"
