"""Real Studio HTTP regressions against lab accounts; only mutate a newly created test thread."""
import pytest

pytestmark = pytest.mark.integration


def _chat(client, headers, text, run_id=None):
    body = {"text": text}
    if run_id:
        body["run_id"] = run_id
    response = client.post("/api/v1/studio/chat", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_new_conversation_does_not_inherit_review_state(client, auth_headers):
    advisor = auth_headers("advisor")
    looked_up = _chat(client, advisor, "review-001")
    fresh = _chat(client, advisor, "确认批准")
    assert fresh["id"] != looked_up["id"]
    assert "已批准" not in fresh["reply"]
    assert "review-001" not in fresh["reply"]
    status = _chat(client, advisor, "现在什么状态")
    assert "review-001" not in status["reply"]
    assert "待审批" not in status["reply"]
    same = _chat(client, advisor, "现在什么状态", looked_up["id"])
    assert same["intent"]["slots"]["review_id"] == "review-001"


def test_review_slot_real_http(client, auth_headers):
    advisor = auth_headers("advisor")
    initial = _chat(client, advisor, "review-001")
    assert initial["intent"]["slots"]["review_id"] == "review-001"
    assert "深圳客户专利邮件审批" in initial["reply"]
    followup = _chat(client, advisor, "现在什么状态", initial["id"])
    assert followup["intent"]["slots"]["review_id"] == "review-001"
    detail = client.get("/api/v1/studio/" + initial["id"], headers=advisor).json()
    assert any(e["kind"] == "tool.called" and e["snapshot"].get("review_id") == "review-001" for e in detail["events"])
    customer = _chat(client, auth_headers("customer"), "review-001")
    assert "无权" in customer["reply"] and "深圳客户专利邮件审批" not in customer["reply"]
    foreign = _chat(client, auth_headers("shanghai"), "review-001")
    assert "深圳客户专利邮件审批" not in foreign["reply"]


def test_explicit_review_decision_bound_to_new_test_thread(client, auth_headers, start_review, runtime_client, runtime_headers):
    headers = auth_headers("advisor")
    thread_id = start_review()
    # Standalone confirmation cannot affect any pending thread.
    fresh = _chat(client, headers, "确认批准 review-001")
    assert "已批准" not in fresh["reply"]
    looked_up = _chat(client, headers, "review-001")
    detail = client.get("/api/v1/studio/" + looked_up["id"], headers=headers).json()
    last = next(e["snapshot"] for e in reversed(detail["events"]) if e["kind"] == "chat.reply")
    choices = last.get("review_choices") or []
    if thread_id in choices:
        chosen = _chat(client, headers, f"选择第{choices.index(thread_id)+1}条", looked_up["id"])
    else:
        chosen = _chat(client, headers, f"选择审批流程 review-001 {thread_id}")
    assert thread_id in chosen["reply"] and "待审批" in chosen["reply"]
    # Only the exact newly created fixture thread can be resumed.
    decided = _chat(client, headers, "确认批准", chosen["id"])
    assert "已批准" in decided["reply"], decided
    state = runtime_client.get(f"/threads/{thread_id}/state", headers=runtime_headers("advisor"))
    assert state.status_code == 200
    assert state.json()["values"]["decision"] == "approve"
    replay = _chat(client, headers, "确认驳回", chosen["id"])
    assert "已驳回" not in replay["reply"]


def test_public_search_egress_denials(client, auth_headers):
    denied = _chat(client, auth_headers("customer"), "搜索开源项目 langgraph")
    assert "未获" in denied["reply"]
    blocked = _chat(client, auth_headers("advisor"), "公开搜索 review-001 内部信息")
    assert "不能包含" in blocked["reply"]
    for item, user in [(denied, "customer"), (blocked, "advisor")]:
        detail = client.get("/api/v1/studio/" + item["id"], headers=auth_headers(user)).json()
        assert not any(e["kind"] == "tool.called" for e in detail["events"])
