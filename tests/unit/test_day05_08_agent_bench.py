"""Check offline scoring semantics, including held-back minimal pairs."""
import pytest

from scripts.labs import day05_08_agent_bench as bench

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("text", "expected"), [
    ("请解释什么是专利分析", "general_qa"),
    ("帮我进行专利分析", "patent"),
    ("请帮专利检索主管办理入职", "onboarding"),
    ("如何办理新员工入职？", "general_qa"),
    ("请为设计岗新人办理入职和账号", "onboarding"),
    ("附件核对如何操作？", "general_qa"),
    ("请核对附件", "file_audit"),
    ("为什么审批失败，请查看待审批任务", "review"),
    ("请批准这条报销审批", "review"),
    ("如何查看 review-123 ？", "review"),
])
def test_consultation_and_action_boundaries(text, expected):
    assert bench.intent.classify_intent(text)["intent"] == expected


def test_scoring_keeps_false_predictions_and_slot_denominators():
    scored = bench.summarize(bench.routes())
    assert scored["total"] == len(bench.INTENTS)
    assert scored["metrics"]["joint_slots"]["total"] == len(bench.SLOTS)
    assert scored["metrics"]["intent"]["passed"] == len(bench.INTENTS)
    wrong = bench.routes([("你好！", "patent", "chat")])[0]
    assert not wrong["passed"] and not wrong["checks"]["intent"] and wrong["checks"]["route"]


async def test_harness_uses_mock_transport_and_scores_only_called_arguments():
    rows = [await bench.quote(c) for c in bench.QUOTE_CASES]
    assert all(r["passed"] for r in rows)
    assert bench.summarize(rows)["metrics"]["argument_and_path"]["total"] == 7
    assert not next(row for row in rows if row["name"] == "wrong_id")["calls"]


async def test_skill_loader_registry_and_integrity_contract():
    rows = [await bench.skill(c) for c in bench.SKILL_CASES]
    assert all(r["passed"] for r in rows)
    assert {row["actual"] for row in rows} == {"loaded", "version", "denied", "rejected"}


async def test_planner_failure_stops_dependents():
    row = await bench.plan(bench.PLANS[-1])
    assert row["passed"] and row["started"] == ["hr"] and row["status"] == "failed"
