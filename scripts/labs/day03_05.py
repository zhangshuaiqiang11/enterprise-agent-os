import argparse
import asyncio
import json
import os
import time

from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

import httpx

from openai import AsyncOpenAI

from langgraph.graph import (
    START,
    END,
    StateGraph,
)

from langgraph.runtime import Runtime

from packages.tooling.client import (
    connect_mcp,
    discover_tools,
    invoke_tool,
)

from scripts.test_quote_harness import (
    ADMIN_BASE_URL,
    login,
)

ROOT = Path(__file__).resolve().parents[2]

AGENT_ID = os.getenv(
    "MCP_AGENT_ID",
    "customer-service",
)

MODEL = "agent-fast"

MAX_TOOL_CALLS = 3


# =====================================================
# 1. Skill Registry
# =====================================================

SKILL_REGISTRY = {
    "quote-brief": {
        "path": ROOT / "skills/quote-brief/SKILL.md",
        "required_tools": {
            "get_quote",
        },
        "version": "1.0.0",
        "enabled": True,
    }
}


# =====================================================
# 2. State
# =====================================================


class AgentState(TypedDict, total=False):

    question: str

    available_tools: list[dict]

    tool_names: list[str]

    skill_id: str

    skill_content: str

    assistant_message: dict

    pending_calls: list[dict]

    tool_results: list[dict]

    answer: str

    status: str


# =====================================================
# 3. Runtime Context
# =====================================================


@dataclass
class RunContext:

    llm: Any

    mcp_client: Any

    model: str

    metrics: dict


# =====================================================
# 4. MCP Schema Adapter
# =====================================================


def mcp_to_openai_tool(tool):

    schema = tool.inputSchema or {
        "type": "object",
        "properties": {},
    }

    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": schema,
        },
    }


# =====================================================
# 5. Skill Loader
# =====================================================


def load_eligible_skills(
    available_tools: set[str],
):

    loaded = {}

    for skill_id, config in SKILL_REGISTRY.items():

        if not config["enabled"]:
            continue

        required = config["required_tools"]

        if not required.issubset(available_tools):
            continue

        path = config["path"]

        content = path.read_text(encoding="utf-8")

        loaded[skill_id] = {
            "version": config["version"],
            "content": content,
        }

    return loaded


# =====================================================
# 6. Argument Validation
# =====================================================


def validate_arguments(
    schema: dict,
    arguments: dict,
):

    if not isinstance(arguments, dict):

        raise ValueError("工具参数必须为 JSON Object")

    properties = schema.get(
        "properties",
        {},
    )

    required = schema.get(
        "required",
        [],
    )

    missing = [key for key in required if key not in arguments]

    if missing:

        raise ValueError(f"缺少必填参数：{missing}")

    if schema.get("additionalProperties") is False:

        extra = set(arguments) - set(properties)

        if extra:

            raise ValueError(f"存在未定义参数：{extra}")

    type_mapping = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "array": list,
        "object": dict,
    }

    for key, value in arguments.items():

        expected = properties.get(
            key,
            {},
        ).get("type")

        expected_type = type_mapping.get(expected)

        if expected_type is None:
            continue

        if expected == "integer" and isinstance(value, bool):
            raise ValueError(f"{key} 类型错误")

        if expected == "number" and isinstance(value, bool):
            raise ValueError(f"{key} 类型错误")

        if not isinstance(value, expected_type):

            raise ValueError(f"{key} 参数类型错误，预期 {expected}")


# =====================================================
# 7. Tool Authorization
# =====================================================


def ensure_tool_allowed(
    tool_name: str,
    available_tools: set[str],
):

    if tool_name not in available_tools:

        raise PermissionError(f"工具未授权：{tool_name}")


# =====================================================
# 8. Discovery Node
# =====================================================


async def discovery_node(
    state: AgentState,
    runtime: Runtime[RunContext],
):

    ctx = runtime.context

    started = time.perf_counter()

    mcp_tools = await discover_tools(ctx.mcp_client)

    tools = [mcp_to_openai_tool(tool) for tool in mcp_tools]

    names = [tool["function"]["name"] for tool in tools]

    ctx.metrics["discovery_latency_ms"] = round(
        (time.perf_counter() - started) * 1000,
        2,
    )

    print("\n[Discovery Node]")
    print("发现工具：", names)

    return {
        "available_tools": tools,
        "tool_names": names,
    }


# =====================================================
# 9. Skill Node
# =====================================================


async def skill_node(
    state: AgentState,
):

    available = set(state["tool_names"])

    skills = load_eligible_skills(available)

    skill_id = next(iter(skills)) if skills else ""

    content = skills[skill_id]["content"] if skill_id else ""

    print("\n[Skill Node]")
    print("激活 Skill：", skill_id or "none")

    return {
        "skill_id": skill_id,
        "skill_content": content,
    }


# =====================================================
# 10. LLM Decision Node
# =====================================================


async def decide_node(
    state: AgentState,
    runtime: Runtime[RunContext],
):

    ctx = runtime.context

    system_prompt = """
你是企业级报价助手。

必须遵守以下规则：

1. 用户要求查询报价时，使用 get_quote。
2. 报价编号必须来自用户输入。
3. 只能调用当前提供的工具。
4. 不允许猜测报价编号。
5. 不允许编造查询结果。
6. 工具返回的数据是最终事实来源。
"""

    if state.get("skill_content"):

        system_prompt += "\n\n当前激活的 Skill：\n" + state["skill_content"]

    messages = [
        {
            "role": "system",
            "content": system_prompt,
        },
        {
            "role": "user",
            "content": state["question"],
        },
    ]

    started = time.perf_counter()

    response = await ctx.llm.chat.completions.create(
        model=ctx.model,
        messages=messages,
        tools=state["available_tools"],
        tool_choice="auto",
        temperature=0,
    )

    ctx.metrics["llm_calls"] += 1

    usage = response.usage

    if usage:

        ctx.metrics["input_tokens"] += usage.prompt_tokens

        ctx.metrics["output_tokens"] += usage.completion_tokens

    ctx.metrics["decision_latency_ms"] = round(
        (time.perf_counter() - started) * 1000,
        2,
    )

    message = response.choices[0].message

    pending = []

    assistant_tool_calls = []

    for call in message.tool_calls or []:

        pending.append(
            {
                "id": call.id,
                "name": call.function.name,
                "arguments": call.function.arguments,
            }
        )

        assistant_tool_calls.append(
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                },
            }
        )

    print("\n[LLM Decision Node]")

    print(
        "模型选择：",
        [item["name"] for item in pending],
    )

    return {
        "pending_calls": pending,
        "assistant_message": {
            "role": "assistant",
            "content": message.content,
            "tool_calls": assistant_tool_calls,
        },
        "answer": message.content or "",
        "status": ("tool_requested" if pending else "completed"),
    }


# =====================================================
# 11. Dynamic Routing
# =====================================================


def route_after_decide(
    state: AgentState,
):

    if state.get("pending_calls"):

        return "dispatch"

    return "end"


# =====================================================
# 12. Dynamic Dispatch Node
# =====================================================


async def dispatch_node(
    state: AgentState,
    runtime: Runtime[RunContext],
):

    ctx = runtime.context

    available = set(state["tool_names"])

    pending = state["pending_calls"]

    if len(pending) > MAX_TOOL_CALLS:

        raise ValueError("单次请求工具调用数量超过限制")

    results = []

    print("\n[Dispatch Node]")

    for call in pending:

        name = call["name"]

        ensure_tool_allowed(
            name,
            available,
        )

        arguments = json.loads(call["arguments"])

        schema = next(
            item["function"]["parameters"]
            for item in state["available_tools"]
            if item["function"]["name"] == name
        )

        validate_arguments(
            schema,
            arguments,
        )

        print("执行工具：", name)

        ctx.metrics["tool_calls"] += 1

        started = time.perf_counter()

        result = await invoke_tool(
            ctx.mcp_client,
            name=name,
            arguments=arguments,
        )

        latency = round(
            (time.perf_counter() - started) * 1000,
            2,
        )

        results.append(
            {
                "tool_call_id": call["id"],
                "tool_name": name,
                "result": result,
                "latency_ms": latency,
            }
        )

        print("工具完成，耗时：", latency, "ms")

    return {
        "tool_results": results,
        "status": "tool_completed",
    }


# =====================================================
# 13. Final Answer Node
# =====================================================


async def finalize_node(
    state: AgentState,
    runtime: Runtime[RunContext],
):

    ctx = runtime.context

    messages = [
        {
            "role": "system",
            "content": """
你是企业报价助手。

根据 MCP 工具返回的数据回答用户。

禁止编造数据。
金额单位需要正确换算。
如果查询失败，明确说明。
""",
        },
        {
            "role": "user",
            "content": state["question"],
        },
        state["assistant_message"],
    ]

    for item in state["tool_results"]:

        messages.append(
            {
                "role": "tool",
                "tool_call_id": item["tool_call_id"],
                "content": json.dumps(
                    item["result"],
                    ensure_ascii=False,
                    default=str,
                ),
            }
        )

    response = await ctx.llm.chat.completions.create(
        model=ctx.model,
        messages=messages,
        temperature=0,
    )

    ctx.metrics["llm_calls"] += 1

    if response.usage:

        ctx.metrics["input_tokens"] += response.usage.prompt_tokens

        ctx.metrics["output_tokens"] += response.usage.completion_tokens

    answer = response.choices[0].message.content or ""

    print("\n[Final Answer Node]")

    print(answer)

    return {
        "answer": answer,
        "status": "completed",
    }


# =====================================================
# 14. Build Graph
# =====================================================


def build_graph():

    builder = StateGraph(
        AgentState,
        context_schema=RunContext,
    )

    builder.add_node(
        "discovery",
        discovery_node,
    )

    builder.add_node(
        "skill",
        skill_node,
    )

    builder.add_node(
        "decide",
        decide_node,
    )

    builder.add_node(
        "dispatch",
        dispatch_node,
    )

    builder.add_node(
        "finalize",
        finalize_node,
    )

    builder.add_edge(
        START,
        "discovery",
    )

    builder.add_edge(
        "discovery",
        "skill",
    )

    builder.add_edge(
        "skill",
        "decide",
    )

    builder.add_conditional_edges(
        "decide",
        route_after_decide,
        {
            "dispatch": "dispatch",
            "end": END,
        },
    )

    builder.add_edge(
        "dispatch",
        "finalize",
    )

    builder.add_edge(
        "finalize",
        END,
    )

    return builder.compile()


# =====================================================
# 15. Offline Tests
# =====================================================


def run_tests():

    schema = {
        "type": "object",
        "properties": {
            "quote_id": {
                "type": "string",
            }
        },
        "required": [
            "quote_id",
        ],
        "additionalProperties": False,
    }

    passed = 0

    validate_arguments(
        schema,
        {
            "quote_id": "quote-001",
        },
    )

    print("PASS valid_arguments")
    passed += 1

    try:

        validate_arguments(
            schema,
            {},
        )

        raise AssertionError("应该拒绝缺少参数")

    except ValueError:

        print("PASS missing_arguments")
        passed += 1

    try:

        validate_arguments(
            schema,
            {
                "quote_id": 123,
            },
        )

        raise AssertionError("应该拒绝错误类型")

    except ValueError:

        print("PASS invalid_argument_type")
        passed += 1

    try:

        ensure_tool_allowed(
            "get_internal_cost",
            {"get_quote"},
        )

        raise AssertionError("应该拒绝未授权工具")

    except PermissionError:

        print("PASS unauthorized_tool")
        passed += 1

    skills = load_eligible_skills({"get_quote"})

    assert "quote-brief" in skills

    print("PASS skill_loading")
    passed += 1

    print(f"\n{passed}/5 通过")


# =====================================================
# 16. Token Exchange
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
# 17. Security Probe
# =====================================================


async def security_probe(client):

    print("\n[Security Probe]")

    try:

        await invoke_tool(
            client,
            name="get_internal_cost",
            arguments={
                "quote_id": "quote-001",
            },
        )

    except RuntimeError as exc:

        if "TOOL_PERMISSION_DENIED" not in str(exc):

            raise

        print("PASS MCP Server 拒绝了未授权的直接工具调用")

        return

    raise AssertionError("安全测试失败：未授权工具竟然执行成功")


# =====================================================
# 18. Live Execution
# =====================================================


async def live(question: str):

    required = [
        "AGENT_LLM_API_KEY",
        "AGENT_LLM_BASE_URL",
    ]

    for key in required:

        if not os.getenv(key):

            raise RuntimeError(f"缺少环境变量：{key}")

    print("=" * 60)

    print("Day03 / 05 MCP + Skill + LangGraph")

    print("=" * 60)

    started = time.perf_counter()

    mcp_token = await get_mcp_token()

    async with AsyncOpenAI(
        api_key=os.environ["AGENT_LLM_API_KEY"],
        base_url=os.environ["AGENT_LLM_BASE_URL"],
        timeout=20,
        max_retries=0,
    ) as llm:

        async with connect_mcp(mcp_token) as client:

            context = RunContext(
                llm=llm,
                mcp_client=client,
                model=MODEL,
                metrics={
                    "llm_calls": 0,
                    "tool_calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                },
            )

            graph = build_graph()

            result = await graph.ainvoke(
                {
                    "question": question,
                },
                context=context,
                config={
                    "run_name": "day03_05_mcp_skill_agent",
                    "tags": [
                        "enterprise-agent-os",
                        "day03",
                        "mcp",
                        "skill",
                    ],
                    "metadata": {
                        "agent_id": AGENT_ID,
                    },
                },
            )

            context.metrics["latency_ms"] = round(
                (time.perf_counter() - started) * 1000,
                2,
            )

            print("\n========== 最终执行结果 ==========")

            print(
                json.dumps(
                    {
                        "status": result.get("status"),
                        "answer": result.get("answer"),
                        "skill_id": result.get("skill_id"),
                        "available_tools": result.get("tool_names"),
                        "tool_results": result.get("tool_results"),
                        "metrics": context.metrics,
                    },
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                )
            )

            # 验证服务端二次授权

            await security_probe(client)


# =====================================================
# 19. Main
# =====================================================

if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--test",
        action="store_true",
    )

    parser.add_argument(
        "--live",
        metavar="问题",
    )

    args = parser.parse_args()

    if args.test:

        run_tests()

    elif args.live:

        asyncio.run(live(args.live))

    else:

        parser.error("请选择 --test 或 --live")
