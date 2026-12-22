"""
Day03 / 06
Interrupt、Resume、非阻塞询问、Human-in-the-Loop

实验：
1. Interrupt
2. Checkpoint
3. Resume
4. 多轮追问
5. Thread 隔离
6. 人工审批
7. 真实 MCP 报价查询

运行：
uv run --env-file .env python -m scripts.labs.day03_06 --test

真实 MCP：
uv run --env-file .env python -m scripts.labs.day03_06 --live
"""

import argparse
import asyncio
import json
import os
import re

from typing import Any, TypedDict
from uuid import uuid4

import httpx

from langgraph.graph import (
    StateGraph,
    START,
    END,
)

from langgraph.types import (
    interrupt,
    Command,
)

from langgraph.checkpoint.memory import InMemorySaver

from packages.tooling.client import (
    connect_mcp,
    invoke_tool,
)

from scripts.test_quote_harness import (
    ADMIN_BASE_URL,
    login,
)

AGENT_ID = os.getenv(
    "MCP_AGENT_ID",
    "customer-service",
)


# =====================================================
# 1. Agent State
# =====================================================


class AgentState(TypedDict, total=False):

    request_id: str

    question: str

    action: str

    quote_id: str

    pending_question: str

    pending_approval_question: str

    approval_status: str

    quote: dict[str, Any]

    action_result: dict[str, Any]

    answer: str

    status: str


# =====================================================
# 2. Helper
# =====================================================


def make_config(thread_id: str):

    return {
        "configurable": {
            "thread_id": thread_id,
        },
        "run_name": "day03_06_interrupt_resume",
        "tags": [
            "enterprise-agent-os",
            "day03",
            "interrupt",
            "resume",
        ],
        "metadata": {
            "lesson": "day03_06",
        },
    }


def get_interrupt_values(result):

    interrupts = result.get(
        "__interrupt__",
        [],
    )

    return [getattr(item, "value", item) for item in interrupts]


def is_waiting(result):

    return bool(result.get("__interrupt__"))


def print_json(data):

    print(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )


# =====================================================
# 3. Graph Builder
# =====================================================


def build_graph(
    quote_lookup,
    submit_review,
):

    builder = StateGraph(AgentState)

    # -------------------------------------------------
    # Node 1：识别用户请求
    # -------------------------------------------------

    def analyze_node(state: AgentState):

        question = state.get(
            "question",
            "",
        )

        action = state.get(
            "action",
            "quote.lookup",
        )

        match = re.search(
            r"\bquote-\d+\b",
            question,
            re.IGNORECASE,
        )

        quote_id = state.get("quote_id") or (match.group(0).lower() if match else "")

        if action not in {
            "quote.lookup",
            "quote.submit_review",
        }:

            return {
                "status": "unsupported",
                "answer": "当前实验不支持该操作。",
            }

        return {
            "action": action,
            "quote_id": quote_id,
            "pending_question": (
                "" if quote_id else "请提供报价编号，例如 quote-001。"
            ),
            "approval_status": (
                "pending" if action == "quote.submit_review" else "not_required"
            ),
            "status": ("ready" if quote_id else "waiting_input"),
        }

    # -------------------------------------------------
    # Node 2：非阻塞询问
    # -------------------------------------------------

    def clarify_node(state: AgentState):

        question = state.get(
            "pending_question",
            "请提供报价编号。",
        )

        print("\n[Interrupt] 等待用户补充信息")

        answer = interrupt(
            {
                "kind": "clarification",
                "request_id": state.get(
                    "request_id",
                    "",
                ),
                "field": "quote_id",
                "question": question,
                "expected_format": "quote-001",
            }
        )

        if isinstance(answer, dict):

            answer = answer.get(
                "quote_id",
                "",
            )

        quote_id = str(answer or "").strip().lower()

        # 参数校验

        if not re.fullmatch(
            r"quote-\d+",
            quote_id,
        ):

            print("[Validation] 报价编号格式错误")

            return {
                "quote_id": "",
                "pending_question": (
                    f"你输入的编号 {quote_id!r} 不正确，" "请重新输入，例如 quote-001。"
                ),
                "status": "waiting_input",
            }

        print(
            "[Resume] 用户提供报价编号：",
            quote_id,
        )

        return {
            "quote_id": quote_id,
            "pending_question": "",
            "status": "ready",
        }

    # -------------------------------------------------
    # Node 3：人工审批
    # -------------------------------------------------

    def approval_node(state: AgentState):

        print("\n[Interrupt] 等待人工审批")

        decision = interrupt(
            {
                "kind": "human_approval",
                "request_id": state.get(
                    "request_id",
                    "",
                ),
                "action": state.get(
                    "action",
                ),
                "quote_id": state.get(
                    "quote_id",
                ),
                "question": (
                    state.get("pending_approval_question")
                    or "是否批准创建该报价审批申请？"
                ),
                "options": [
                    "approve",
                    "reject",
                ],
            }
        )

        if isinstance(decision, dict):

            approved = decision.get("approved")

        else:

            approved = decision

        if not isinstance(approved, bool):

            return {
                "approval_status": "waiting_input",
                "pending_approval_question": ("请明确选择批准或拒绝。"),
                "status": "waiting_approval",
            }

        if approved:

            print("[Resume] 人工审批通过")

            return {
                "approval_status": "approved",
                "status": "approved",
            }

        print("[Resume] 人工审批拒绝")

        return {
            "approval_status": "rejected",
            "status": "rejected",
        }

    # -------------------------------------------------
    # Node 4：执行实际业务
    # -------------------------------------------------

    async def execute_node(state: AgentState):

        action = state["action"]

        quote_id = state["quote_id"]

        print("\n[Execute] 开始执行")

        # 查询报价

        if action == "quote.lookup":

            result = await quote_lookup(quote_id)

            if isinstance(result, dict) and "price_cents" in result:

                price = result["price_cents"] / 100

                answer = (
                    f"报价编号：{quote_id}\n"
                    f"报价名称：{result.get('title')}\n"
                    f"报价金额：{price:,.2f} 元"
                )

            else:

                answer = json.dumps(
                    result,
                    ensure_ascii=False,
                    default=str,
                )

            return {
                "quote": result,
                "answer": answer,
                "status": "completed",
            }

        # 审批操作
        # 本实验使用模拟执行器，不修改真实审批数据。

        if action == "quote.submit_review":

            result = await submit_review(
                quote_id,
                state.get("request_id", ""),
            )

            return {
                "action_result": result,
                "answer": "报价审批申请已提交。",
                "status": "completed",
            }

        return {
            "status": "unsupported",
            "answer": "不支持的操作。",
        }

    # -------------------------------------------------
    # Node 5：审批拒绝
    # -------------------------------------------------

    def reject_node(state: AgentState):

        return {
            "status": "rejected",
            "answer": ("人工审批已拒绝，" "系统未执行后续操作。"),
        }

    # -------------------------------------------------
    # Conditional Routing
    # -------------------------------------------------

    def route_after_analyze(state):

        if state.get("status") == "unsupported":

            return "reject"

        if not state.get("quote_id"):

            return "clarify"

        if state.get("action") == "quote.submit_review":

            return "approval"

        return "execute"

    def route_after_clarify(state):

        if not state.get("quote_id"):

            return "clarify"

        if state.get("action") == "quote.submit_review":

            return "approval"

        return "execute"

    def route_after_approval(state):

        status = state.get("approval_status")

        if status == "approved":

            return "execute"

        if status == "rejected":

            return "reject"

        return "approval"

    # -------------------------------------------------
    # Register Nodes
    # -------------------------------------------------

    builder.add_node(
        "analyze",
        analyze_node,
    )

    builder.add_node(
        "clarify",
        clarify_node,
    )

    builder.add_node(
        "approval",
        approval_node,
    )

    builder.add_node(
        "execute",
        execute_node,
    )

    builder.add_node(
        "reject",
        reject_node,
    )

    # -------------------------------------------------
    # Register Edges
    # -------------------------------------------------

    builder.add_edge(
        START,
        "analyze",
    )

    builder.add_conditional_edges(
        "analyze",
        route_after_analyze,
        {
            "clarify": "clarify",
            "approval": "approval",
            "execute": "execute",
            "reject": "reject",
        },
    )

    builder.add_conditional_edges(
        "clarify",
        route_after_clarify,
        {
            "clarify": "clarify",
            "approval": "approval",
            "execute": "execute",
        },
    )

    builder.add_conditional_edges(
        "approval",
        route_after_approval,
        {
            "approval": "approval",
            "execute": "execute",
            "reject": "reject",
        },
    )

    builder.add_edge(
        "execute",
        END,
    )

    builder.add_edge(
        "reject",
        END,
    )

    # -------------------------------------------------
    # Checkpointer
    # -------------------------------------------------

    return builder.compile(checkpointer=InMemorySaver())


# =====================================================
# 4. Offline Test
# =====================================================


async def run_tests():

    lookup_calls = []

    review_calls = []

    async def fake_quote_lookup(quote_id):

        lookup_calls.append(quote_id)

        return {
            "id": quote_id,
            "title": "发明专利申请",
            "price_cents": 500000,
        }

    async def fake_submit_review(
        quote_id,
        request_id,
    ):

        review_calls.append(
            {
                "quote_id": quote_id,
                "request_id": request_id,
            }
        )

        return {"status": "submitted_simulated"}

    graph = build_graph(
        fake_quote_lookup,
        fake_submit_review,
    )

    passed = 0

    # -------------------------------------------------
    # Test 1：Interrupt
    # -------------------------------------------------

    config = make_config("test-clarify-001")

    first = await graph.ainvoke(
        {
            "request_id": "test-clarify-001",
            "question": "帮我查询报价",
        },
        config=config,
    )

    assert is_waiting(first)

    assert get_interrupt_values(first)[0]["kind"] == "clarification"

    print("PASS interrupt")
    passed += 1

    # -------------------------------------------------
    # Test 2：Resume
    # -------------------------------------------------

    resumed = await graph.ainvoke(
        Command(resume={"quote_id": "quote-001"}),
        config=config,
    )

    assert resumed["status"] == "completed"

    assert resumed["quote_id"] == "quote-001"

    print("PASS resume")
    passed += 1

    # -------------------------------------------------
    # Test 3：错误回答后重新询问
    # -------------------------------------------------

    config = make_config("test-invalid-001")

    first = await graph.ainvoke(
        {
            "request_id": "test-invalid-001",
            "question": "查询报价",
        },
        config=config,
    )

    invalid = await graph.ainvoke(
        Command(resume={"quote_id": "hello"}),
        config=config,
    )

    assert is_waiting(invalid)

    valid = await graph.ainvoke(
        Command(resume={"quote_id": "quote-002"}),
        config=config,
    )

    assert valid["status"] == "completed"

    assert valid["quote_id"] == "quote-002"

    print("PASS invalid_answer_reprompt")
    passed += 1

    # -------------------------------------------------
    # Test 4：非阻塞 Thread 隔离
    # -------------------------------------------------

    config_a = make_config("thread-A")

    config_b = make_config("thread-B")

    # A 等待用户输入

    result_a = await graph.ainvoke(
        {
            "request_id": "thread-A",
            "question": "查询报价",
        },
        config=config_a,
    )

    assert is_waiting(result_a)

    # B 直接执行

    result_b = await graph.ainvoke(
        {
            "request_id": "thread-B",
            "question": "查询 quote-003",
        },
        config=config_b,
    )

    assert result_b["status"] == "completed"

    # A 恢复

    result_a = await graph.ainvoke(
        Command(resume={"quote_id": "quote-004"}),
        config=config_a,
    )

    assert result_a["status"] == "completed"

    assert result_a["quote_id"] == "quote-004"

    print("PASS non_blocking_thread_isolation")
    passed += 1

    # -------------------------------------------------
    # Test 5：审批通过
    # -------------------------------------------------

    config = make_config("approval-yes")

    first = await graph.ainvoke(
        {
            "request_id": "approval-yes",
            "question": "为 quote-001 创建审批",
            "action": "quote.submit_review",
        },
        config=config,
    )

    assert is_waiting(first)

    assert get_interrupt_values(first)[0]["kind"] == "human_approval"

    approved = await graph.ainvoke(
        Command(
            resume={
                "approved": True,
                "comment": "审核通过",
            }
        ),
        config=config,
    )

    assert approved["status"] == "completed"

    assert len(review_calls) == 1

    print("PASS human_approval")
    passed += 1

    # -------------------------------------------------
    # Test 6：审批拒绝
    # -------------------------------------------------

    config = make_config("approval-no")

    first = await graph.ainvoke(
        {
            "request_id": "approval-no",
            "question": "为 quote-002 创建审批",
            "action": "quote.submit_review",
        },
        config=config,
    )

    rejected = await graph.ainvoke(
        Command(
            resume={
                "approved": False,
            }
        ),
        config=config,
    )

    assert rejected["status"] == "rejected"

    # 拒绝后不能调用真实业务执行器

    assert len(review_calls) == 1

    print("PASS approval_rejection")
    passed += 1

    print("\n" + "=" * 55)

    print(f"Day03 / 06：{passed}/6 PASS")

    print("=" * 55)


# =====================================================
# 5. MCP Token
# =====================================================


async def get_mcp_token():

    async with httpx.AsyncClient(
        base_url=ADMIN_BASE_URL,
        timeout=10,
    ) as admin:

        admin_token = await login(admin)

        admin.headers["Authorization"] = f"Bearer {admin_token}"

        response = await admin.post(f"/api/v1/lab/mcp/{AGENT_ID}/token")

        response.raise_for_status()

        return response.json()["access_token"]


# =====================================================
# 6. Real MCP Live
# =====================================================


async def run_live():

    print("\nDay03 / 06 真实 MCP Interrupt 实验")

    mcp_token = await get_mcp_token()

    async with connect_mcp(mcp_token) as client:

        async def quote_lookup(quote_id):

            return await invoke_tool(
                client,
                name="get_quote",
                arguments={
                    "quote_id": quote_id,
                },
            )

        async def submit_review(
            quote_id,
            request_id,
        ):

            raise RuntimeError("Live 实验禁止执行真实审批写操作")

        graph = build_graph(
            quote_lookup,
            submit_review,
        )

        # =============================================
        # Thread A：先发起一个缺少参数的请求
        # =============================================

        thread_a = "day03-06-A-" + uuid4().hex

        config_a = make_config(thread_a)

        print("\n========== Thread A ==========")

        result_a = await graph.ainvoke(
            {
                "request_id": thread_a,
                "question": "帮我查询一下报价",
            },
            config=config_a,
        )

        print("A 当前状态：", result_a["status"])

        print("A Interrupt：")

        print_json(get_interrupt_values(result_a))

        snapshot = await graph.aget_state(config_a)

        print("\nA Checkpoint：")

        print("Next Nodes：", snapshot.next)

        print(
            "Saved Question：",
            snapshot.values.get("pending_question"),
        )

        # =============================================
        # Thread B：A 等待期间，处理其他用户请求
        # =============================================

        thread_b = "day03-06-B-" + uuid4().hex

        config_b = make_config(thread_b)

        print("\n========== Thread B ==========")

        result_b = await graph.ainvoke(
            {
                "request_id": thread_b,
                "question": "帮我查询 quote-001 的报价",
            },
            config=config_b,
        )

        print("B 当前状态：", result_b["status"])

        print("B 执行结果：")

        print(result_b.get("answer"))

        assert result_b["status"] == "completed"

        # =============================================
        # 恢复 Thread A
        # =============================================

        print("\n========== Resume Thread A ==========")

        result_a = await graph.ainvoke(
            Command(resume={"quote_id": "quote-001"}),
            config=config_a,
        )

        print("A 恢复状态：", result_a["status"])

        print("A 最终结果：")

        print(result_a.get("answer"))

        assert result_a["status"] == "completed"

        print("\nLIVE EXPERIMENT PASS")


# =====================================================
# 7. Main
# =====================================================

if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--test",
        action="store_true",
    )

    parser.add_argument(
        "--live",
        action="store_true",
    )

    args = parser.parse_args()

    if args.test:

        asyncio.run(run_tests())

    elif args.live:

        asyncio.run(run_live())

    else:

        parser.error("请选择 --test 或 --live")
