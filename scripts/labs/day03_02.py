"""Day 03 · 02/10 | 离线报价图。只依赖 LangGraph，在 1.3.4 上验证。

python day03_02.py --step             观察节点提交的更新和合并后的快照
python day03_02.py --case mismatch    模拟模型编错编号
python day03_02.py --test             回归所有路径
python day03_02.py --conflict         复现并行写冲突，再演示修复

每个样例独立调用，无持久化。所有模型决策、价格、HTTP 状态都是教学数据。
"""

import argparse
import json
import operator
import re
from typing import Annotated, Literal, TypedDict

from langgraph.errors import InvalidUpdateError
from langgraph.graph import END, START, StateGraph


# 1. 输入只接收问题。其他字段由图内部的节点计算。
class Question(TypedDict):
    question: str


class State(Question, total=False):
    action: Literal["get_quote", "ask_user", "unsupported"]
    proposed_id: str | None
    ids: list[str]
    quote_id: str
    route: Literal["lookup", "clarify", "reject"]
    events: Annotated[list[str], operator.add]
    tool_calls: int
    status: str
    answer: str


# 2. 并行节点。用预录的模型结果代替上节课的 await harness.decide(...)。
# 元组依次为问题、模拟意图、模型提议的编号、预期状态、预期工具调用次数。
CASES = {
    "ok": ("帮我查询 quote-001 的报价。", "get_quote", "quote-001", "completed", 1),
    "missing": ("帮我查报价。", "ask_user", None, "waiting_input", 0),
    "sensitive": ("查 quote-001 的内部成本。", "unsupported", None, "unsupported", 0),
    "multiple": (
        "查 quote-001 和 quote-002。",
        "get_quote",
        "quote-001",
        "waiting_input",
        0,
    ),
    "mismatch": ("查 quote-001。", "get_quote", "quote-009", "waiting_input", 0),
    "denied": ("查 quote-002。", "get_quote", "quote-002", "denied", 1),
    "absent": ("查 quote-003。", "get_quote", "quote-003", "not_found", 1),
    "bad": ("查 quote-004。", "get_quote", "quote-004", "failed", 1),
    "repeat": (
        "查 quote-001，确认是 quote-001。",
        "get_quote",
        "quote-001",
        "completed",
        1,
    ),
}
DECISIONS = {q: (action, proposed) for q, action, proposed, _, _ in CASES.values()}
ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])quote-[0-9]{3}(?![A-Za-z0-9_-])",
    re.IGNORECASE | re.ASCII,
)


def decide(state: State) -> dict:
    action, proposed_id = DECISIONS[state["question"]]
    return {"action": action, "proposed_id": proposed_id, "events": ["decide"]}


def extract(state: State) -> dict:

    ids = sorted({value.lower() for value in ID_PATTERN.findall(state["question"])})

    return {
        "ids": ids,
        "events": ["extract"],
    }


# 3. 汇合后再比较两条支路的结果。只有通过校验才给子图 quote_id。
def validate(state: State) -> dict:
    # 高优先级安全规则
    if state["action"] == "unsupported":

        return {
            "route": "reject",
        }

    proposed = state.get("proposed_id")

    # 校验模型提取的编号，并统一规范化
    canonical = (
        proposed.lower()
        if isinstance(proposed, str) and ID_PATTERN.fullmatch(proposed)
        else None
    )

    # 模型判断、实际输入及标准编号必须一致
    if state["action"] == "get_quote" and canonical and state["ids"] == [canonical]:

        return {
            "route": "lookup",
            "quote_id": canonical,
        }

    # 参数不完整或存在歧义
    return {
        "route": "clarify",
    }


def choose(state: State) -> Literal["lookup", "clarify", "reject"]:
    return state["route"]


def clarify(state: State) -> dict:
    return {
        "status": "waiting_input",
        "answer": "请确认唯一的报价编号。",
        "tool_calls": 0,
    }


def reject(state: State) -> dict:
    return {"status": "unsupported", "answer": "仅支持公开报价查询。", "tool_calls": 0}


# 4. 子图边界。只传入校验通过的编号，只交回需要的结果。
class LookupInput(TypedDict):
    quote_id: str


class LookupOutput(TypedDict):
    status: str
    answer: str
    tool_calls: int


class LookupState(LookupInput, total=False):
    status: str
    answer: str
    tool_calls: int
    http_code: int
    body: dict


def fetch(state: LookupInput) -> dict:
    # 独立的模拟服务。真实项目的权限仍交给 QuoteService.execute_tool。
    code, body = {
        "quote-001": (200, {"id": "quote-001", "price_cents": 128050}),
        "quote-002": (403, {}),
        "quote-003": (404, {}),
        "quote-004": (200, {"id": "quote-999", "price_cents": 100}),
    }.get(state["quote_id"], (404, {}))
    return {"http_code": code, "body": body, "tool_calls": 1}


def render(state: LookupState) -> dict:
    code, body = state["http_code"], state["body"]
    if code in (401, 403):
        return {"status": "denied", "answer": "当前账号无法访问该报价。"}
    if code == 404:
        return {"status": "not_found", "answer": "未找到可访问的报价记录。"}
    price = body.get("price_cents")
    if (
        code != 200
        or body.get("id") != state["quote_id"]
        or type(price) is not int
        or price < 0
    ):
        return {"status": "failed", "answer": "报价数据校验失败。"}
    yuan, cents = divmod(price, 100)
    return {
        "status": "completed",
        "answer": f"{state['quote_id']} 报价 {yuan:,}.{cents:02d} 元。",
    }


def build_lookup():
    sub = StateGraph(LookupState, input_schema=LookupInput, output_schema=LookupOutput)
    sub.add_node("fetch", fetch)
    sub.add_node("render", render)
    sub.add_edge(START, "fetch")
    sub.add_edge("fetch", "render")
    sub.add_edge("render", END)
    return sub.compile()


# 5. 组装父图。练习时保留内部字段供观察，正式接口只返回白名单字段。
def build_graph():
    g = StateGraph(State, input_schema=Question)
    g.add_node("decide", decide)
    g.add_node("extract", extract)
    g.add_node("validate", validate)
    g.add_node("lookup", build_lookup())
    g.add_node("clarify", clarify)
    g.add_node("reject", reject)
    g.add_edge(START, "decide")
    g.add_edge(START, "extract")
    g.add_edge(["decide", "extract"], "validate")
    g.add_conditional_edges(
        "validate",
        choose,
        {
            "lookup": "lookup",
            "clarify": "clarify",
            "reject": "reject",
        },
    )
    for name in ("lookup", "clarify", "reject"):
        g.add_edge(name, END)
    return g.compile()


# 6. 从一次执行里同时看两种流。不要用 invoke 再 stream 重跑业务。
def watch(graph, case, step):
    question = CASES[case][0]
    for part in graph.stream(
        {"question": question},
        stream_mode=["updates", "values"],
        subgraphs=True,
        version="v2",
    ):
        scope = "子图" if part["ns"] else "父图"
        kind = "更新" if part["type"] == "updates" else "快照"
        print(f"\n{scope} · {kind}", json.dumps(part["data"], ensure_ascii=False))
        if step:
            input("按回车继续观察 > ")


def test_cases(graph):
    for name, (question, _, _, expected, calls) in CASES.items():
        out = graph.invoke({"question": question})
        assert (out["status"], out["tool_calls"]) == (expected, calls), out
        assert sorted(out["events"]) == ["decide", "extract"], out
        assert ("quote_id" in out) == bool(calls), out
        assert not {"body", "http_code"} & out.keys(), out
        if expected == "completed":
            assert out["answer"] == "quote-001 报价 1,280.50 元。", out
        print(f"PASS {name:10} {out['route']:8} {expected:14} 工具 {calls} 次")
    print(f"{len(CASES)}/{len(CASES)} 通过")


# 7. 故障实验。保持节点和边完全相同，只改变 events 的合并规则。
class Plain(TypedDict):
    events: list[str]


class Merged(TypedDict):
    events: Annotated[list[str], operator.add]


def parallel(schema):
    g = StateGraph(schema)
    g.add_node("a", lambda s: {"events": ["A"]})
    g.add_node("b", lambda s: {"events": ["B"]})
    for name in ("a", "b"):
        g.add_edge(START, name)
        g.add_edge(name, END)
    return g.compile().invoke({"events": ["start"]})


def conflict():
    try:
        parallel(Plain)
    except InvalidUpdateError as exc:
        print("复现预期冲突", type(exc).__name__, exc)
    else:
        raise AssertionError("预期普通字段发生并行写冲突")
    result = parallel(Merged)
    assert result["events"][0] == "start" and sorted(result["events"][1:]) == ["A", "B"]
    print("加上 reducer 后", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, default="ok")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--step", action="store_true")
    modes.add_argument("--test", action="store_true")
    modes.add_argument("--conflict", action="store_true")
    args = parser.parse_args()
    if args.conflict:
        conflict()
    elif args.test:
        test_cases(build_graph())
    else:
        watch(build_graph(), args.case, args.step)
