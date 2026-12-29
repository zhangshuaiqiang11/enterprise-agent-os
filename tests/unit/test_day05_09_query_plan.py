from types import SimpleNamespace

import pytest

from packages.data_sources.query_plan import Metric, Rejected, compile_query, parse

pytestmark = pytest.mark.unit
USER = SimpleNamespace(permissions=("agent:invoke", "quote:read", "file:read"),
                       tenant_id="tenant_abc", user_id="actor_xyz")
CATALOG = [{"name": name, "columns": [{"name": c} for c in cols.split()]} for name, cols in (
    ("quotes", "id tenant_id title price_cents cost_cents status"),
    ("asset_files", "tenant_id owner_id status media_kind filename"),
)]


@pytest.mark.parametrize("question,metric", [
    ("我能查看的已发布报价有多少条", Metric.COUNT),
    ("已发布报价总金额", Metric.SUM),
    ("已发布报价平均金额", Metric.AVG),
    ("超过1000元的报价有多少条", Metric.COUNT),
    ("金额最高的前5条报价", Metric.TOP),
    ("我的文件按类型统计", Metric.TYPES),
    ("我的文件有多少个", Metric.FILES),
    ("请帮我统计一下我的已发布文件有多少？", Metric.FILES),
])
def test_examples(question, metric):
    plan = parse(question)
    assert plan.metric == metric
    query = compile_query(plan, CATALOG, USER)
    assert USER.tenant_id not in query.sql and USER.user_id not in query.sql
    assert "cost_cents" not in query.sql and "filename" not in query.sql
    assert ":tenant" in query.sql and ":actor" in query.sql
    assert query.params["fetch"] <= 51
    if metric == Metric.TOP:
        assert query.params["fetch"] == 6


@pytest.mark.parametrize("question", [
    "报价多少", "报价有多少", "查询成本", "我的文件按内容统计", "金额最高的前51条报价",
    "上月的报价总金额", "所有租户的报价数量", "已发布报价总金额和我的文件数量",
    "金额最高的前１ ２条报价", "超过1 00元的报价数量", "超过1.123元的报价数量",
    "超过1. 2元的报价数量", "SELECT * FROM iam.quotes", "报价数量；删除数据",
])
def test_never_drop_unhandled_qualifiers(question):
    with pytest.raises(Rejected):
        parse(question)


def test_threshold_is_bound_in_cents():
    q = compile_query(parse("超过１２３.０１元的报价数量"), CATALOG, USER)
    assert q.params["above"] == 12301 and "123" not in q.sql
    assert q.sql == compile_query(parse("超过0.01元的报价数量"), CATALOG, USER).sql


def test_catalog_is_not_authority():
    with pytest.raises(Rejected, match="重新发现"):
        compile_query(parse("已发布报价总金额"), CATALOG[1:], USER)
    for permissions in (("agent:invoke", "data:manage"), ("quote:read",), ("agent:invoke", "quote:cost")):
        with pytest.raises(Rejected, match="业务查询权限"):
            compile_query(parse("报价数量"), CATALOG, SimpleNamespace(permissions=permissions))
