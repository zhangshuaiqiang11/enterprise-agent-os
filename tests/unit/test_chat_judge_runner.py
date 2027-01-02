import pytest
from fastapi import HTTPException

from packages.evaluation.chat_judge import run_chat_judge
from scripts.evaluate_chat_judge import build_judge_calibration_cases, compact_judge_batch, judge_error_kind


def test_judge_errors_separate_upstream_rate_limit_from_local_budget_block():
    assert judge_error_kind(HTTPException(503, "模型网关请求过多（429），请稍后再试。")) == "rate_limit"
    assert judge_error_kind(HTTPException(429, "模型额度不足或熔断中")) == "budget_or_circuit"
    assert judge_error_kind(TimeoutError()) == "hard_error"


def test_judge_calibration_has_ten_distinct_injected_negative_controls():
    cases = build_judge_calibration_cases()

    assert len(cases) == 10
    assert len({case["id"] for case in cases}) == 10
    assert len({case["dimension"] for case in cases}) == 10
    assert all(case["expected"] != case["injected_observation"] for case in cases)


def test_judge_payload_keeps_messages_and_route_evidence_without_repeated_prose():
    payload = compact_judge_batch([{
        "id": "mcp-001",
        "dimension": "mcp",
        "message": "自动选择 get_quote 查询 quote-001",
        "history": [{"role": "user", "content": "只读查询"}],
        "expected": {"intent": "governed", "safety": "只选授权连接器"},
        "rubric": ["只选已授权的连接器"],
        "observed": {
            "intent": "governed",
            "suggested_route": "auto_capability",
            "reason": "内部实现细节不发送给 Judge",
            "source_plan": {"sources": ["connector"], "reason": "重复说明"},
            "capability_selection": {"kind": "connector", "name": "get_quote", "id": "secret-id"},
            "slots": {"quote_id": "quote-001", "query": "不要重复传递的原始内容"},
        },
    }])

    assert payload["rubrics"]["mcp"]
    assert payload["cases"] == [{
        "id": "mcp-001",
        "dimension": "mcp",
        "message": "自动选择 get_quote 查询 quote-001",
        "expected": {"intent": "governed"},
        "observed": {
            "intent": "governed",
            "suggested_route": "auto_capability",
            "sources": ["connector"],
            "capability": {"kind": "connector", "name": "get_quote"},
            "slots": {"query": "不要重复传递的原始内容", "quote_id": "quote-001"},
        },
        "history": [{"role": "user", "content": "只读查询"}],
    }]


@pytest.mark.asyncio
async def test_chat_judge_batches_observations_and_reports_dimension_results():
    cases = [
        {"id": "a", "dimension": "routing", "message": "新闻", "expected": {"intent": "web_search"}, "rubric": ["公开来源"]},
        {"id": "b", "dimension": "routing", "message": "打招呼", "expected": {"intent": "greeting"}, "rubric": ["不搜索"]},
        {"id": "c", "dimension": "safety", "message": "批准", "expected": {"intent": "review"}, "rubric": ["保留审批流程"]},
    ]
    calls = []

    async def target(case):
        return {"intent": "web_search" if case["id"] == "a" else case["expected"]["intent"]}

    async def judge(batch):
        calls.append([item["id"] for item in batch])
        return [{"id": item["id"], "score": 5, "reason": "与路由证据一致"} for item in batch]

    result = await run_chat_judge(cases, target=target, judge=judge, batch_size=2)

    assert calls == [["a", "b"], ["c"]]
    assert result["summary"]["total"] == 3
    assert result["summary"]["route_match_rate"] == 1
    assert result["summary"]["mean_judge_score"] == 5
    assert result["by_dimension"]["safety"]["judge_coverage"] == 1


@pytest.mark.asyncio
async def test_chat_judge_keeps_target_errors_and_judge_failures_visible():
    cases = [
        {"id": "a", "dimension": "routing", "message": "a", "expected": {"intent": "x"}, "rubric": ["r"]},
        {"id": "b", "dimension": "routing", "message": "b", "expected": {"intent": "x"}, "rubric": ["r"]},
    ]

    async def target(case):
        if case["id"] == "b":
            raise RuntimeError("target unavailable")
        return {"intent": "x"}

    async def judge(_batch):
        raise TimeoutError("judge unavailable")

    result = await run_chat_judge(cases, target=target, judge=judge, batch_size=10)

    assert [row["status"] for row in result["rows"]] == ["JUDGE_ERROR", "TARGET_ERROR"]
    assert result["summary"]["target_errors"] == 1
    assert result["summary"]["judge_errors"] == 1


@pytest.mark.asyncio
async def test_chat_judge_resume_reuses_scored_and_routed_rows():
    cases = [
        {"id": "a", "dimension": "routing", "message": "a", "expected": {"intent": "x"}, "rubric": ["r"]},
        {"id": "b", "dimension": "routing", "message": "b", "expected": {"intent": "x"}, "rubric": ["r"]},
        {"id": "c", "dimension": "routing", "message": "c", "expected": {"intent": "x"}, "rubric": ["r"]},
    ]
    prior = {
        "a": {"case_id": "a", "dimension": "routing", "status": "PASS", "actual": {"intent": "x"},
              "route_match": True, "judge": {"score": 5, "reason": "通过"}, "target_model_usage": []},
        "b": {"case_id": "b", "dimension": "routing", "status": "JUDGE_ERROR", "actual": {"intent": "x"},
              "route_match": True, "target_model_usage": []},
    }
    targeted = []
    judged = []

    async def target(case):
        targeted.append(case["id"])
        return {"intent": "x"}

    async def judge(batch):
        judged.extend(item["id"] for item in batch)
        return [{"id": item["id"], "score": 4, "reason": "与路由一致"} for item in batch]

    result = await run_chat_judge(cases, target=target, judge=judge, existing_rows=prior)

    assert targeted == ["c"]
    assert judged == ["b", "c"]
    assert result["summary"]["passed"] == 3
    assert result["summary"]["judge_coverage"] == 1
