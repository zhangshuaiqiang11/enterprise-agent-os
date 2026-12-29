from copy import deepcopy

import pytest

from packages.knowledge import agentic, retrieval, service
from packages.orchestration.intent import classify_intent
from scripts.labs.day05_08_compare import compare
from scripts.labs.day05_08_evidence_eval import contains, score_probe
from scripts.labs.day05_08_model_eval import summary

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text,term,found", [
    ("预算 160", "60", False), ("3.80", "3.8", False), ("8.60", "60", False),
    ("４８ GB", "48GB", True), ("有９４ | 6.0", "94|6.0", True),
])
def test_anchor(text, term, found):
    assert contains(text, term) is found


def test_refusal_requires_state_and_explicit_response():
    reject = service._answer("问题", [])
    for reason, answer, ok in [("no_evidence", reject, True), ("clarify", reject, False),
                               ("missing_field", "到账了", False), ("evidence", reject, False)]:
        assert score_probe({"refs": []}, [], answer, reason) == {"refusal_recall": ok}


def test_evidence_cannot_join_distinct_spans_or_leak_citation_number():
    case = {"refs": [{"doc": "d", "page": 2, "terms": ["上限", "1"]}]}
    citations = [{"doc": "d", "page": 2, "text": text} for text in ("上限", "1")]
    score = score_probe(case, citations, "上限 [1]", "evidence")
    assert not score["all_evidence"] and not score["answer_terms_all"]


def report():
    data = dict.fromkeys(("dataset_sha256", "corpus_sha256", "pages_sha256", "retrieval",
                         "embedding", "top_k", "grader"), "frozen")
    data.update(roster=[["holdout", "q", False]],
                rows=[dict(group="holdout", query="q", expects_answer=False, scores={"refusal_recall": False})])
    return data


@pytest.mark.parametrize("change", ["missing", "empty", "invalid", "bad_label", "version"])
def test_compare_refuses_unpaired_scores(change):
    a = report()
    b = deepcopy(a)
    item = b["rows"][0]
    if change == "missing":
        item["scores"].clear()
    elif change == "empty":
        b["rows"].clear()
    elif change == "invalid":
        item["scores"]["refusal_recall"] = float("nan")
    elif change == "bad_label":
        item["gold_source_valid"] = False
    else:
        b["grader"] = "drift"
    with pytest.raises(ValueError):
        compare(a, b)


def test_small_slices_do_not_fake_certainty():
    a, b = report(), report()
    b["rows"][0]["scores"]["refusal_recall"] = True
    result = compare(a, b)["holdout"]["refusal_recall"]
    assert result["improved"] == result["n"] == 1
    assert result["paired_bootstrap_95"] is None


def test_subject_bound_fields():
    assert agentic.required_field("甲公司的编号是多少？") == "编号"
    assert agentic.field_span("甲公司的编号是多少？", "编号", "甲公司 编号：A01。")
    assert not agentic.field_span("甲公司的发票抬头是什么？", "发票抬头", "甲公司欠费。乙公司发票抬头为乙公司。")
    assert agentic.plan_query("请问甲公司、乙公司的最新报价分别是多少？").subjects == ("甲公司", "乙公司")


def test_mention_of_attribute_is_not_value():
    fields = agentic.record_requirements("用的是哪个品牌的存储卡？")
    assert agentic.record_span(fields, "存储卡品牌为甲。") == "存储卡品牌为甲"
    assert not agentic.record_span(fields, "存储卡品牌、拍摄条件影响速度。")


def test_separate_current_sections_survive_one_subquery():
    hits = [{"text": text, "element_type": "section", "matched_subqueries": ["价格与交期"]}
            for text in ["## 待确认的最新报价\n1200元", "## 现行报价\n800元", "## 当前交期\n周二"]]
    answer = service._answer("最新报价与交期", hits)
    assert "800元" in answer and "周二" in answer and "1200元" not in answer


def test_wrong_model_cannot_match():
    rows = [dict(text="EOS R50 的规格", embedding=retrieval.embed("EOS R50 的规格"))]
    assert not retrieval.rank("EOS R500 的规格", rows)


def test_table_range_and_adjacent_sentence():
    hit = {"text": "| 折扣 | 审批人 |\n| 低于 3% | 甲 |\n| 超过 3% 且不超过 8% | 乙 |"}
    assert "乙" in service._answer("折扣超过3%且不超过8%时审批人是谁？", [hit])
    hit = {"text": "应记录操作日志。日志留存不少于五天。"}
    assert "五天" in service._answer("操作日志留存多久？", [hit])


@pytest.mark.parametrize("question, expected", [
    ("审批是什么", "general_qa"), ("请解释审批流程", "general_qa"), ("附件怎么上传", "general_qa"),
    ("如何查看review-123？", "review"), ("为什么失败，请帮我做一次专利检索", "patent"),
])
def test_route_regression(question, expected):
    assert classify_intent(question)["intent"] == expected


def test_model_trial_summary_does_not_average_away_a_failure():
    cases = [[dict(decision_ok=b, tool_ok=b, outcome_ok=b, error=None,
                   usage=dict(input_tokens=4, output_tokens=1)) for b in (True, False, True)]]
    stats = summary(cases)
    assert stats["pass_all"] == 0 and stats["pass_any"] == 1 and stats["tokens"] == 15


@pytest.mark.parametrize("query, yes, no", [
    ("最终获批的折扣是多少？", "折扣 5% 已批准", "折扣 5% 待审批"),
    ("实际哪一天交付？", "2025-01-03 已交付", "计划于2025-01-03交付"),
    ("2025年5月1日目录价？", "适用期间：2025-04-01 至 2025-05-01\n目录价\n| 货品 | 200 |",
     "适用期间：2025-04-01 至 2025-04-30\n目录价\n| 货品 | 200 |"),
    ("输入 6000 tokens 同时处理八个请求实测 P95？",
     "| 输入 | 请求 | P95 |\n| 6000 | 8 | 2.1 |",
     "| 输入 | 请求 | P95 |\n| 6000 | 4 | 2.1 |\n| 4000 | 8 | 1.0 |"),
    ("HEIF 大尺寸优质文件大小？", "文件大小/可拍摄张数\nHEIF | 【优】【大】 | 8 | 500",
     "文件大小/可拍摄张数\nJPEG | 【优】【大】 | 8 | 500"),
])
def test_conditional_evidence(query, yes, no):
    kind = agentic.evidence_constraint(query)
    assert kind
    span = agentic.constraint_span(kind, query, yes)
    assert span and span in yes
    assert agentic.constraint_span(kind, query, no) is None


def test_partitions_distinct_questions_and_preserves_comparisons():
    parts = agentic.plan_query("哪个组件编号？读取了几篇样本？")
    assert parts.subqueries == ["哪个组件编号", "读取了几篇样本"]
    assert agentic.plan_query("甲公司、乙公司的报价分别多少？以最新要求为准。").subjects == ("甲公司", "乙公司")


def test_cannot_use_model_stage_as_deployed_result():
    q = "客户接入后端到端首 token 的实测时间是多少？"
    kind = agentic.evidence_constraint(q)
    assert agentic.constraint_span(kind, q, "模型实测2秒。端到端要求不高于4秒。") is None
    assert agentic.constraint_span(kind, q, "端到端实测3.2秒。") == "端到端实测3.2秒"


def test_gate_blocks_misses_and_reports_only_trace_id():
    from scripts.labs.day05_08_observe import diagnose
    a = report()
    x = a["rows"][0]
    x.update(metrics=dict(plan_ms=1, retrieval_ms=9, total_ms=12, graph_calls=0, stop_reason="evidence"),
             trace="t", plan={"route": "hybrid"}, answer="私人材料")
    a["roster"].append(["holdout", "q2", True])
    a["rows"].append(dict(x, query="q2", expects_answer=True,
                          scores=dict(no_answer_rate=False, evidence_recall=1, all_evidence=True, answer_terms_all=True)))
    b = deepcopy(a)
    a["rows"][0]["scores"]["refusal_recall"] = True
    output = diagnose(a, b)
    assert output["decision"] == "hold" and len(output["blockers"]) == 2
    assert output["candidate"]["latency_ms"]["total_ms"]["p95"] == 12
    assert "私人材料" not in str(output)
    assert diagnose(a, a)["decision"] == "requires_human_review"


def test_comparison_retains_shared_article_and_rejects_other_customer():
    query = "条例第七条有哪些要求？除此之外还需提供哪两项？"
    assert agentic.plan_query(query).subqueries == [query]
    q = "甲方项目端到端首 token 延迟实测是多少？"
    kind = agentic.evidence_constraint(q)
    assert agentic.constraint_span(kind, q, "完整应用实测3秒", "乙方项目.md") is None
    assert agentic.constraint_span(kind, q, "完整应用实测3秒", "甲方项目.md")


def test_mention_of_device_does_not_entail_a_measurement():
    q = "麦克风的额定灵敏度是多少 dB？"
    kind = agentic.evidence_constraint(q)
    assert not agentic.constraint_span(kind, q, "兼容某麦克风。")
    assert agentic.constraint_span(kind, q, "麦克风灵敏度为 -38 dB。")


def test_catalog_line_must_contain_the_requested_item():
    q = "一项检修服务的含税目录单价是多少？"
    kind = agentic.evidence_constraint(q)
    assert not agentic.constraint_span(kind, q, "检修服务不含差旅。\n| 配件 | 800 |")
    assert agentic.constraint_span(kind, q, "| 检修服务 | 800 |")


@pytest.mark.parametrize("value", ["-60", "−60", "1,060", "960", "60,000", "0.60"])
def test_do_not_let_partial_amounts_pass(value):
    assert not contains(value, "60")


def test_unsupported_number_does_not_pass():
    ref = dict(doc="demo", page=1, terms=["60"])
    assert not score_probe({"refs": [ref]}, [], "60", "no_evidence")["answer_terms_all"]


def test_skill_checks_are_independent_of_action_label():
    from scripts.labs.day05_08_skill_eval import grade
    sample = {"use_skill": True, "next": "draft", "review": False, "text": "报价74655元。"}
    checks = grade("published", sample)
    assert checks["scope"] and checks["branch"]
    assert not checks["amount"] and not checks["format"] and not checks["review"]
    assert all(grade("no_id", {"use_skill": True, "next": "ask_id", "text": "请提供编号"}).values())
