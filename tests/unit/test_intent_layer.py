import pytest

from packages.orchestration.intent import (
    build_chat_reply,
    classify_intent,
    extract_chat_history,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,expected_intent",
    [
        ("在吗", "greeting"),
        ("还在吗？", "greeting"),
        ("你好！", "greeting"),
        ("hi", "greeting"),
        ("帮我统计第三集分镜和配音附件", "file_audit"),
        ("上传角色图片到 MinIO 并做沙箱核对", "file_audit"),
        ("查看审批任务 review-001", "review"),
        ("流程入职，只要账号，不要设备", "onboarding"),
        ("我是 HR，帮专利翻译主管办理入职，账号和知识库", "onboarding"),
        ("前端和后端两个人同时入职", "onboarding_ambiguous"),
        ("帮我分析固态电池专利权利要求", "patent"),
        ("今天公司食堂几点开饭", "general_qa"),
    ],
)
def test_classify_intent_accepts_any_input_and_preserves_raw_text(text, expected_intent):
    res = classify_intent(text)
    assert res["intent"] == expected_intent
    assert res["raw_text"] == text.strip()
    assert res["label"]
    assert res["reason"]
    reply = build_chat_reply(res)
    assert isinstance(reply, str) and len(reply) > 0


@pytest.mark.unit
def test_multiturn_memory_recalls_user_identity():
    events = [
        {"kind": "start", "snapshot": {"raw_text": "我是kyen，知道吗"}},
        {"kind": "chat.reply", "snapshot": {"answer": "记住了，你好 kyen！"}},
    ]
    history = extract_chat_history(events)
    assert history == [
        {"role": "user", "content": "我是kyen，知道吗"},
        {"role": "assistant", "content": "记住了，你好 kyen！"},
    ]
    parsed = classify_intent("我是谁？")
    reply = build_chat_reply(
        parsed,
        history=history,
        user_context={"username": "shanghai", "tenant_id": "shanghai"},
    )
    assert "kyen" in reply
    assert "shanghai" in reply
