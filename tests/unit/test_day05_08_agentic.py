import pytest

from packages.knowledge.agentic import plan_query

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("query", "route", "parts"),
    [
        ("Osmo Pocket 3 录像分辨率和帧率是多少？", "table", 1),
        ("为什么从旧方案改成新方案，当前报价依据是什么？", "multi_hop", 2),
        ("这个版本替代了哪些旧版规定？", "graph", 1),
        ("差旅报销需要哪些材料？", "hybrid", 1),
        ("政策", "clarify", 0),
    ],
)
def test_agentic_router_is_deterministic_and_bounded(query, route, parts):
    plan = plan_query(query)
    assert plan.route == route
    assert len(plan.subqueries) == parts
    assert 1 <= plan.max_steps <= 4


def test_comparison_keeps_metric_and_one_subject_per_query():
    plan = plan_query("甲公司、乙公司、丙公司三个客户要求的峰值同时处理请求数分别是多少？")
    assert plan.subjects == ("甲公司", "乙公司", "丙公司")
    assert all("同时处理请求数" in q for q in plan.subqueries)
    assert len(plan.subqueries) + 1 <= plan.max_steps
    assert plan_query("甲公司、乙公司、丙公司、丁公司四个客户的报价分别是多少？").route == "clarify"
    assert plan_query("产品规格中，有效像素是多少？").route == "table"


def test_field_guard_and_pdf_wraps():
    from packages.knowledge.agentic import required_field
    from packages.knowledge.service import _answer, _percentile

    assert required_field("请查询这个镜头的库存编号是多少？") == "库存编号"
    assert required_field("怎样从4K短片提取帧？") is None
    assert _percentile(list(range(1, 21)), .95) == 19
    snippet = "连续工作年限\n自用工之日起计算。"
    assert _answer("连续工作年限", [{"text": snippet}]) == snippet + " [1]"
