from types import SimpleNamespace

import pytest

from packages.orchestration.chat_capabilities import _connector_arguments, _skill_mentions, select_capability


@pytest.mark.asyncio
async def test_quote_summary_selects_mcp_then_skill_without_mention():
    assert await select_capability(None, "根据 quote-001 起草客户报价摘要") == {"kind": "quote_brief", "id": "quote-001"}
    assert (await select_capability(None, "请起草报价摘要"))["kind"] == "clarify"
    assert await select_capability(None, "不要起草报价摘要") is None
    assert await select_capability(None, "解释一下如何生成报价摘要") is None
    assert await select_capability(None, "把报价摘要发送给客户") is None


def test_custom_skill_can_match_task_word_order():
    assert _skill_mentions("帮我把简历里的项目经历梳理一下", "简历项目梳理")
    assert not _skill_mentions("帮我梳理会议安排", "简历项目梳理")


def test_separate_read_only_requests_do_not_match_the_stop_command():
    from fastapi import HTTPException
    from packages.orchestration.governed import plan

    nodes = plan("分别查一下 quote-001 的对外报价和 review-001 的审批状态")
    assert [(node.capability, node.argument) for node in nodes] == [
        ("get_quote", "quote-001"), ("get_case_review", "review-001"),
    ]
    with pytest.raises(HTTPException):
        plan("查看 quote-001，别查 review-001")


@pytest.mark.asyncio
async def test_knowledge_ref_stays_local_in_a_news_question():
    from apps.admin_api.routers import studio
    from packages.tooling.public_search import validate_query

    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    text = "今天有什么新闻？ @kb:" + "a" * 32
    parsed = await studio.detect_chat_intent(text, [], user)
    assert parsed["intent"] == "governed" and parsed["suggested_route"] == "parallel"
    with pytest.raises(ValueError):
        validate_query(text)


@pytest.mark.asyncio
async def test_person_question_and_source_correction_route_to_local_evidence():
    from apps.admin_api.routers import studio

    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    question = "李雷做过哪些AI项目？"
    correction = "奇怪了，我说的是知识库里面的。"
    original = await studio.detect_chat_intent(question, [], user)
    history = [{"role": "user", "content": question},
               {"role": "assistant", "content": "请直接查另一个人"},
               {"role": "user", "content": correction}]
    resumed = await studio.detect_chat_intent(correction, history, user)
    for parsed in (original, resumed):
        assert parsed["capability_selection"] == {"kind": "internal_knowledge", "subject": "李雷"}
        assert parsed["task_text"] == question
    assert resumed["raw_text"] == correction


def test_person_evidence_requires_exact_subject_and_preserves_project_references():
    from packages.knowledge.pipeline import subject_passages
    from packages.orchestration.internal_knowledge import _result_text

    def hit(document, index, name, text):
        return {"document_id": document, "index": index, "filename": name, "text": text, "page": 2, "version": 1}

    rows = [hit("cv", 0, "李雷_简历.pdf", "姓名：李雷\n项目经历"),
            hit("cv", 1, "李雷_简历.pdf", "文档审核系统    开发工程师    2025.1-2025.3"),
            hit("other", 0, "李雷鸣_简历.pdf", "姓名：李雷鸣\n完全不同的项目"),
            hit("roster", 0, "团队项目.txt", "李雷负责申请分类。\n韩梅梅负责文案。")]
    hits = subject_passages(rows, "李雷")
    assert [h["document_id"] for h in hits] == ["cv", "cv", "roster"]
    assert "韩梅梅" not in hits[-1]["text"]
    answer = _result_text([{"answer": "摘录 [1]", "hits": hits}], "李雷做过哪些项目？", "李雷")
    assert "文档审核系统" in answer and "第 2 页" in answer and "完全不同" not in answer


@pytest.mark.asyncio
async def test_person_followups_recover_after_old_generic_replies_and_stop_on_topic_change(monkeypatch):
    from apps.admin_api.routers import studio
    from packages.orchestration import chat_routing

    async def unexpected_model(*args, **kwargs):
        pytest.fail("人物续问应直接解析当前人物和查询范围")

    monkeypatch.setattr(chat_routing, "detect_intent", unexpected_model)
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    history = [{"role": "user", "content": "李雷做过哪些AI项目？"},
               {"role": "assistant", "content": "项目记录", "chat_task": {
                   "internal_knowledge": True, "subject": "李雷", "text": "李雷做过哪些AI项目？"}},
               {"role": "user", "content": "他会哪些技术？"},
               {"role": "assistant", "content": "旧通用答案说没有权限，并提到另一个姓名"},
               {"role": "user", "content": "他主要负责什么？"},
               {"role": "assistant", "content": "旧通用答案"}]
    for question in ("他会哪些技术？", "他懂什么技术？", "技术栈呢？", "他主要负责什么？",
                     "他的主要职责是什么？", "李雷熟悉哪些技术？"):
        parsed = await studio.detect_chat_intent(question, history, user)
        assert parsed["capability_selection"] == {"kind": "internal_knowledge", "subject": "李雷"}
        assert parsed["task_text"] == question
    changed = history + [{"role": "user", "content": "讲个笑话"}, {"role": "assistant", "content": "好。"}]
    parsed = await studio.detect_chat_intent("他会哪些技术？", changed, user)
    assert parsed["capability_selection"]["kind"] == "clarify"


@pytest.mark.parametrize(("question", "expected", "exclude"), [
    ("他会哪些技术？", ["Python", "FastAPI", "Vue"], ["申请单过审", "工作经验"]),
    ("他主要负责什么？", ["申请单过审", "业务接口交付"], ["FastAPI", "工作经验", "参与评优"]),
])
def test_person_field_evidence_excludes_unrelated_profile_and_other_sections(question, expected, exclude):
    from packages.knowledge.person_evidence import field_overview, field_passages, person_field
    from packages.orchestration.internal_knowledge import _result_text

    parts = [
        "姓名：李雷\n工作经验：6年\n专业技能\n• 后端：Python、FastAPI",
        "• 前端：Vue\n工作经历\n工作内容：\n• 负责申请单过审、异常流转。\n• 负责业务接口交付。",
        "工作业绩：\n• 参与评优\n项目经历\n其他内容。",
    ]
    rows = [{"document_id": "cv", "filename": "李雷_简历.pdf", "version": 1, "index": i, "page": i + 1,
             "text": content} for i, content in enumerate(parts)]
    field = person_field(question)
    assert field_overview(question, "李雷", field)
    assert not field_overview("他的技术栈是否包含 Python？", "李雷", "skills")
    filtered = field_passages(rows, field)
    reply = _result_text([{"hits": filtered, "answer": "无关的整段简历"}], question, "李雷")
    assert all(value in reply for value in expected)
    assert all(value not in reply for value in [*exclude, "无关的整段简历", "姓名"])
    assert "第 2 页" in reply


def test_registered_connector_extracts_one_schema_valid_business_id():
    tool = SimpleNamespace(capability="get_quote", definition={"schema": {
        "type": "object", "properties": {"quote_id": {"type": "string", "pattern": "^quote-[0-9]+$"}},
        "required": ["quote_id"], "additionalProperties": False,
    }})
    assert _connector_arguments(tool, "用 MCP get_quote 查 quote-001 的报价") == {"quote_id": "quote-001"}
    assert _connector_arguments(tool, "用 MCP get_quote 查 quote-001 和 quote-002") is None
    assert _connector_arguments(tool, '调用 get_quote {"quote_id": "quote-001", "tenant_id": "none"}') is None


@pytest.mark.asyncio
async def test_chat_uses_bare_number_to_complete_previous_quote_brief():
    from apps.admin_api.routers import studio
    from packages.orchestration.chat_routing import next_chat_task

    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    pending = await studio.detect_chat_intent("请起草报价摘要", [], user)
    state = next_chat_task(pending, {"need_scope": True})
    history = [{"role": "assistant", "content": "比如 quote-999", "chat_task": state}]
    parsed = await studio.detect_chat_intent("quote-001", history, user)
    assert parsed["raw_text"] == "quote-001"
    assert parsed["capability_selection"] == {"kind": "quote_brief", "id": "quote-001"}
    assert "quote-999" not in parsed["task_text"]


def test_chat_event_drops_waiting_flags_from_previous_turn(monkeypatch):
    from apps.admin_api.routers import studio

    recorded = []
    def capture(run, node, kind, status, **changes):
        run.doc["state"].update(changes)
        recorded.append(run.doc["state"].copy())

    monkeypatch.setattr(studio, "event", capture)
    run = SimpleNamespace(doc={"state": {"need_scope": True, "tool": "previous", "chat_task": {"text": "old"}}})
    studio.write_chat_turn(run, {"intent": "governed", "raw_text": "quote-001",
                                "capability_selection": {"kind": "quote_brief", "id": "quote-001"}},
                           "报价草稿", {"outcome": "completed", "source": "governed"})
    assert recorded[-1]["outcome"] == "completed"
    assert not any(recorded[-1].get(key) for key in ("need_scope", "tool", "chat_task"))


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "text", "expected"), [
    ("knowledge", "只看交付部分", "先查项目交接"),
    ("skill", "改成三条要点", "先查项目交接"),
    ("asset", "同样的方式核对 review-002", "核对 review-002"),
    ("connector", "还是用刚才那个查 quote-002", "查 quote-002"),
])
async def test_followup_reuses_only_a_revalidated_target(monkeypatch, kind, text, expected):
    from apps.admin_api.routers import studio
    from packages.orchestration import chat_routing
    from packages.orchestration.intent import extract_chat_history

    target = {"kind": kind, "id": "target", "name": "示例能力"}
    selected = {**target, "local": True, "internal": True, "arguments": {"quote_id": "quote-001"}}
    state = chat_routing.next_chat_task(
        {"raw_text": "先查项目交接", "intent": "governed", "capability_selection": selected},
        {"outcome": "completed"},
    )
    assert state["target"] == target
    history = extract_chat_history([
        {"kind": "chat.reply", "snapshot": {"answer": "受控正文", "source": "governed", "chat_task": state}},
    ])
    calls = []
    async def select(user, task, *, target=None):
        calls.append((task, target))
        return {**selected, "arguments": {"quote_id": "quote-002"}}

    monkeypatch.setattr(chat_routing, "select_capability", select)
    user = SimpleNamespace(user_id="u", username="u", tenant_id="t", roles=[], permissions=[])
    parsed = await studio.detect_chat_intent(text, history, user)
    assert parsed["raw_text"] == text
    assert expected in parsed["task_text"] and "受控正文" not in parsed["task_text"]
    assert calls == [(parsed["task_text"], target)]

    async def revoked(*args, **kwargs):
        return None

    monkeypatch.setattr(chat_routing, "select_capability", revoked)
    parsed = await studio.detect_chat_intent(text, history, user)
    assert parsed["capability_selection"]["kind"] == "clarify"
