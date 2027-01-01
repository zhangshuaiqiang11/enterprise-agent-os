import asyncio

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from packages.governance.asset_contract import Definition
from packages.orchestration.chat_progress import ChatProgress
from packages.orchestration.governed import Node, asset_batch, compile_layers, execute, plan, summarize
from packages.orchestration.intent import extract_chat_history


def test_multi_intent_fan_out_and_skill_dependency():
    definition = Definition(name="核对", tools=["get_quote", "get_case_review"], skills=["quote-brief"])
    nodes = plan("调用多个子代理 查询 quote-001 和 review-001", definition)
    assert [[n.capability for n in layer] for layer in compile_layers(nodes)] == [
        ["get_quote", "get_case_review"], ["quote-brief"]
    ]
    assert nodes[1].dependencies == (nodes[0].id,)
    assert plan("@skill:quote-brief quote-001")[0].argument == "quote-001"
    assert len(plan("查询 quote-001 和 review-001")) == 2


@pytest.mark.parametrize("query", [
    "调用多个子代理 批准 review-001 和查询 quote-001",
    "/parallel 查询 quote-001 的实际成本",
    "查询报价和审批单号 quote-001",
    "@skill:quote-brief",
    "@tool:public_web_search 查询 quote-001",
    "/parallel 查询 quote-001 quote-002 quote-003 quote-004 quote-005 quote-006 quote-007",
])
def test_reject_unsafe_or_incomplete_plan(query):
    with pytest.raises(HTTPException):
        plan(query)


def test_contract_and_dag_validation():
    for kwargs in (
        dict(tools=["get_quote"], model="arbitrary"),
        dict(skills=["quote-brief"], tools=["get_case_review"]),
        dict(tools=["public_web_search", "get_quote"]),
    ):
        with pytest.raises(ValidationError):
            Definition(name="invalid", **kwargs)
    with pytest.raises(HTTPException) as exc:
        plan("查询 review-001", Definition(name="报价", tools=["get_quote"]))
    assert exc.value.status_code == 403
    for nodes in ([Node("a","model","",("b",))],
                  [Node("a","model","",("b",)),Node("b","model","",("a",))],
                  [Node("a","model",""),Node("a","model","")]):
        with pytest.raises(ValueError):
            list(compile_layers(nodes))


async def test_real_fan_out_isolation_dependency_and_progress():
    nodes = [Node("a","get_quote","001"), Node("b","get_case_review","002"),
             Node("c","quote-brief","",("a",))]
    ready = set()
    barrier = asyncio.Event()
    timeline = []
    events = []
    async def runner(node, parents):
        timeline.append(("start", node.id))
        if node.id in ("a","b"):
            assert not parents
            ready.add(node.id)
            if len(ready) == 2:
                barrier.set()
            await asyncio.wait_for(barrier.wait(), 1)
        else:
            assert [p["id"] for p in parents] == ["a"]
        timeline.append(("finish", node.id))
        return {"answer": node.id}
    with ChatProgress().capture(events.append):
        result = await execute(nodes, runner, 2)
    assert result["status"] == "completed"
    assert timeline[:2] == [("start","a"),("start","b")]
    assert timeline[-2:] == [("start","c"),("finish","c")]
    assert sum(e["status"]=="running" for e in events) == 3
    assert all(n["elapsed_ms"] >= 0 for n in result["nodes"])


async def test_partial_failure_skips_dependency():
    nodes = [Node("a","get_quote","001"), Node("b","get_case_review","002"),
             Node("c","quote-brief","",("a",))]
    async def runner(node, _):
        if node.id == "a":
            raise HTTPException(403, "private failure content")
        assert node.id == "b"
        return {"answer":"审批证据"}
    result = await execute(nodes,runner)
    assert result["status"] == "partial"
    assert [n["status"] for n in result["nodes"]] == ["denied","completed","skipped"]
    assert "private failure content" not in summarize(result)


def test_explicit_agent_assignments_and_history_context_isolation():
    a,b="asset-"+"a"*32,"asset-"+"b"*32
    assert asset_batch(f"/parallel @agent:{a} 查询报价；@agent:{b} 查询审批") == [
        (a,"查询报价"),(b,"查询审批")]
    with pytest.raises(HTTPException):
        asset_batch(f"/parallel @agent:{a} A；@agent:{a} B")
    for source in ("governed", "tool", "mcp", "public_mcp"):
        history = extract_chat_history([{"kind":"chat.reply","snapshot":{"source":source,"answer":"SECRET"}}])
        assert "SECRET" not in history[0]["content"]
