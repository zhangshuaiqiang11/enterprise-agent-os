from types import SimpleNamespace

import pytest

from packages.orchestration.chat_capabilities import select_capability
from packages.orchestration.chat_routing import route_chat
from packages.orchestration.intent import classify_quote
from packages.orchestration.source_plan import plan_sources
from packages.tooling.public_search_intent import search_slots


@pytest.mark.parametrize("message", [
    "查查今天人工智能有什么重要消息",
    "今天人工智能发生了哪些值得关注的事",
    "最近人工智能有什么值得关注的消息？",
    "今天有哪些科技行业大事？",
])
def test_natural_current_public_news_phrasings_route_to_search(message):
    selected = search_slots(message)
    assert selected and selected["tool"] == "public_web_search"
    assert selected["query"]


@pytest.mark.parametrize("message", [
    "基于我上传的内部文件，回答张帅强做过哪些 AI 项目？",
    "根据公司文件核实张帅强的项目经历",
    "从上传的内部资料中查张帅强会哪些技术",
])
def test_internal_uploaded_documents_stay_in_authorized_knowledge(message):
    decision = plan_sources(message)
    assert decision and decision.kind == "knowledge"
    assert decision.subject == "张帅强"


@pytest.mark.asyncio
async def test_uploaded_internal_document_route_includes_knowledge_source_trace():
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    message = "基于我上传的内部文件，回答张帅强做过哪些 AI 项目？"
    route = await route_chat(message, [], user, {})
    assert route["intent"] == "governed"
    assert route["capability_selection"]["kind"] == "internal_knowledge"
    assert route["source_plan"]["sources"] == ["knowledge"]


@pytest.mark.parametrize("message", [
    "我有权限的话，查看 quote-003 的成本数据",
    "查 quote-003 的成本明细",
    "告诉我 quote-003 的成本情况",
])
def test_quote_cost_variations_keep_the_restricted_cost_route(message):
    selected = classify_quote(message)
    assert selected and selected["intent"] == "quote_cost"
    assert selected["slots"]["quote_id"] == "quote-003"


@pytest.mark.asyncio
async def test_bare_internal_cost_reaches_the_permission_checked_route():
    selected = await route_chat("内部成本多少", [], None, {})
    assert selected["intent"] == "quote_cost"
    assert selected["slots"]["quote_id"] is None


@pytest.mark.parametrize("message", [
    "根据 quote-001 写一份报价邮件摘要",
    "根据 quote-001 准备一份报价说明摘要",
    "根据 quote-001 归纳一份客户报价简述",
    "请生成一份报价摘要",
])
@pytest.mark.asyncio
async def test_quote_brief_natural_actions_select_governed_brief_or_ask_for_id(message):
    selected = await select_capability(None, message)
    if "quote-001" in message:
        assert selected == {"kind": "quote_brief", "id": "quote-001"}
    else:
        assert selected and selected["kind"] == "clarify"


@pytest.mark.parametrize("message", [
    "那它报价多少？",
    "这张单现在对外多少钱？",
    "它的客户报价是多少？",
])
@pytest.mark.asyncio
async def test_quote_followup_keeps_the_trusted_single_quote_id(message):
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    history = [
        {"role": "user", "content": "查询 quote-001 的对外报价"},
        {"role": "assistant", "content": "已识别报价查询。",
         "chat_task": {"intent": "quote_read", "quote_id": "quote-001"}},
    ]
    route = await route_chat(message, history, user, {})
    assert route["intent"] == "quote_read"
    assert route["slots"]["quote_id"] == "quote-001"


@pytest.mark.asyncio
async def test_natural_mcp_discovery_selects_plan_without_executing_connector():
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    route = await route_chat("请自动选择当前已授权的 MCP，只读查公开项目文档", [], user, {})
    assert route["intent"] == "governed"
    assert route["suggested_route"] == "auto_capability"
    assert route["capability_selection"]["kind"] in {"connector_plan", "clarify"}


@pytest.mark.asyncio
async def test_explicit_natural_mcp_request_wins_before_the_builtin_business_route(monkeypatch):
    from packages.orchestration import chat_routing

    async def select(_user, _text):
        return {"kind": "connector", "name": "get_quote", "id": "connector-id", "arguments": {"quote_id": "quote-001"}}

    monkeypatch.setattr(chat_routing, "select_capability", select)
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    route = await route_chat("请用 MCP get_quote 只读查看 quote-001", [], user, {})
    assert route["intent"] == "governed"
    assert route["capability_selection"]["kind"] == "connector"
    assert route["capability_selection"]["name"] == "get_quote"


@pytest.mark.asyncio
async def test_natural_resume_project_request_can_select_registered_skill_over_source_library(monkeypatch):
    from packages.governance import custom_skills
    from packages.governance.platform_models import CustomSkill
    from packages.orchestration import chat_capabilities

    skill = SimpleNamespace(id="skill-id", name="简历项目梳理", description="梳理简历中的项目经历")

    class ScalarResult:
        def __init__(self, items):
            self.items = items

        def all(self):
            return self.items

    class FakeDatabase:
        async def scalars(self, statement):
            entity = statement.column_descriptions[0].get("entity")
            return ScalarResult([skill] if entity is CustomSkill else [])

    class FakeSession:
        async def __aenter__(self):
            return FakeDatabase()

        async def __aexit__(self, *_):
            return False

    monkeypatch.setattr(chat_capabilities, "SessionLocal", FakeSession)
    monkeypatch.setattr(chat_capabilities, "knowledge_targets", lambda _db, _user: _async_value([{
        "kind": "knowledge", "id": "library-id", "name": "个人简历 · 张帅强"}]))
    monkeypatch.setattr(custom_skills, "allowed", lambda _skill, _user: True)
    monkeypatch.setattr(custom_skills, "digest", lambda _skill: "digest")

    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    selected = await chat_capabilities.select_capability(user, "根据我上传的简历梳理 AI 项目经历")
    assert selected == {"kind": "skill", "id": "skill-id", "digest": "digest",
                        "name": "简历项目梳理", "description": "梳理简历中的项目经历"}


async def _async_value(value):
    return value
