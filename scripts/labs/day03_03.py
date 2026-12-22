"""Day 03 / 03  将 LangGraph 接入已有的报价助手。

在项目根目录运行。默认走离线回归，只有 --live 才发起登录和真实调用。
uv run python -m scripts.labs.day03_03 --test
uv run --env-file .env python -m scripts.labs.day03_03 --live "查 quote-001 的报价。"

建议按 build_graph → run → decide → fetch 的顺序阅读。lab 引用上一课的本地模块。
本课只处理单次请求，未启用持久化。主图与子图共享同一个请求的 Context。
"""

import argparse
import json
import asyncio
import os
import time
from dataclasses import dataclass
from uuid import uuid4

import httpx
from langgraph.graph import START, END, StateGraph
from langgraph.runtime import Runtime
from openai import AsyncOpenAI, OpenAIError, APITimeoutError
from pydantic import ValidationError

from packages.agents.quote_assistant.harness import QuoteHarness
from packages.agents.quote_assistant.schemas import AgentResult, ExecutionMetrics
from scripts.labs import day03_02 as lab
from scripts.test_quote_harness import ADMIN_BASE_URL, login


@dataclass
class Context:
    """每次调用创建一个实例。只有 decide 写模型计数，只有 fetch 写工具计数。"""

    harness: QuoteHarness
    request_id: str
    metrics: ExecutionMetrics
    live: bool


async def decide(state: lab.State, runtime: Runtime[Context]) -> dict:
    ctx = runtime.context
    decision = await ctx.harness.decide(state["question"], ctx.metrics)
    return {
        "action": decision.action,
        "proposed_id": decision.quote_id,
        "events": ["decide"],
    }


async def fetch(state: lab.LookupInput, runtime: Runtime[Context]) -> dict:
    ctx = runtime.context
    # 工具指标按尝试次数计。即使 HTTP 超时，这一次尝试仍会被记录。
    ctx.metrics.tool_calls += 1
    response = await ctx.harness.api.get(
        f"/api/v1/quotes/customer/{state['quote_id']}/get_quote",
        headers={"X-Request-ID": ctx.request_id},
    )
    if ctx.live:
        print(
            f"agent_request_id={ctx.request_id}",
            f"api_request_id={response.headers.get('X-Request-ID', '-')}",
            f"http={response.status_code}",
        )

    # 只保留 render 所需的字段，错误响应正文不入图。
    body = {}
    if response.status_code == 200:
        data = response.json()
        if isinstance(data, dict):
            quote = data.get("result", data.get("data", data))
            if isinstance(quote, dict):
                body = {"id": quote.get("id"), "price_cents": quote.get("price_cents")}
    elif response.status_code not in (401, 403, 404):
        response.raise_for_status()

    return {
        "http_code": response.status_code,
        "body": body,
        "tool_calls": ctx.metrics.tool_calls,
    }


def build_graph():
    # 复用上一课的校验、格式化和路由。替换两个 I/O 节点。
    sub = StateGraph(
        lab.LookupState,
        input_schema=lab.LookupInput,
        output_schema=lab.LookupOutput,
        context_schema=Context,
    )
    sub.add_node("fetch", fetch)
    sub.add_node("render", lab.render)
    sub.add_edge(START, "fetch")
    sub.add_edge("fetch", "render")
    sub.add_edge("render", END)

    g = StateGraph(
        lab.State,
        input_schema=lab.Question,
        output_schema=lab.LookupOutput,
        context_schema=Context,
    )
    g.add_node("decide", decide)
    g.add_node("extract", lab.extract)
    g.add_node("validate", lab.validate)
    g.add_node("clarify", lab.clarify)
    g.add_node("reject", lab.reject)
    g.add_node("lookup", sub.compile())

    g.add_edge(START, "decide")
    g.add_edge(START, "extract")
    g.add_edge(["decide", "extract"], "validate")
    # choose 返回值与目标节点同名，这里可以省略映射表。
    g.add_conditional_edges("validate", lab.choose)
    for name in ("lookup", "clarify", "reject"):
        g.add_edge(name, END)
    return g.compile()


async def run(graph, harness, question, *, live) -> AgentResult:
    ctx = Context(harness, str(uuid4()), ExecutionMetrics(), live)
    started = time.perf_counter()
    status = "failed"
    try:
        async with asyncio.timeout(20):
            out = await graph.ainvoke({"question": question}, context=ctx)
        status, answer = out["status"], out["answer"]
    except ValidationError:
        answer = "模型返回的决策格式不合法。"
    except (TimeoutError, httpx.TimeoutException, APITimeoutError):
        answer = "任务执行超时。"
    except OpenAIError:
        answer = "模型服务调用失败。"
    except httpx.HTTPError:
        answer = "报价服务请求失败。"
    except ValueError:
        answer = "返回数据解析失败。"

    ctx.metrics.latency_ms = round((time.perf_counter() - started) * 1000, 2)
    return AgentResult(
        request_id=ctx.request_id, status=status, answer=answer, metrics=ctx.metrics
    )


async def live_query(graph, question):
    # 本课使用独立的 customer 会话，不把用户令牌写入 State。
    async with httpx.AsyncClient(base_url=ADMIN_BASE_URL, timeout=5) as api:
        try:
            token = await login(api)
        except httpx.HTTPError as exc:
            raise SystemExit(f"登录失败，请检查 18000 服务及实验账号。{exc}") from exc
        api.headers["Authorization"] = f"Bearer {token}"
        async with AsyncOpenAI(
            api_key=os.environ["AGENT_LLM_API_KEY"],
            base_url=os.environ["AGENT_LLM_BASE_URL"],
            timeout=15,
            max_retries=0,
        ) as llm:
            harness = QuoteHarness(llm=llm, api=api, model="agent-fast")
            result = await run(graph, harness, question, live=True)
            print(result.model_dump_json(indent=2))


# 以下为测试辅助代码。先读上面的运行逻辑，再回来看如何模拟服务故障。
async def test_cases(graph):
    extra = {
        "bad_llm": ("查询报价", None, None, "failed", 0),
        "timeout": ("查 quote-001", "get_quote", "quote-001", "failed", 1),
        "bad_json": ("查 quote-001", "get_quote", "quote-001", "failed", 1),
        "http_500": ("查 quote-001", "get_quote", "quote-001", "failed", 1),
    }
    cases = {**lab.CASES, **extra}
    for name, (question, action, proposed, expected, count) in cases.items():
        calls = []
        prompts = []

        def mock(request):
            if request.url.host == "llm.test":
                prompts.append(json.loads(request.content)["messages"][-1]["content"])
                content = json.dumps({"action": action, "quote_id": proposed})
                return httpx.Response(
                    200,
                    json={
                        "id": "offline",
                        "created": 1,
                        "model": "agent-fast",
                        "object": "chat.completion",
                        "choices": [
                            {
                                "index": 0,
                                "finish_reason": "stop",
                                "message": {"role": "assistant", "content": content},
                            }
                        ],
                        "usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 2,
                            "total_tokens": 12,
                        },
                    },
                )

            assert request.method == "GET"
            assert request.url.path == f"/api/v1/quotes/customer/{proposed}/get_quote"
            calls.append(request.headers["X-Request-ID"])
            if name == "timeout":
                raise httpx.ReadTimeout("离线模拟超时")
            if name == "bad_json":
                return httpx.Response(200, content=b"invalid")
            if name == "http_500":
                return httpx.Response(500)
            fixture = lab.fetch({"quote_id": proposed})
            return httpx.Response(
                fixture["http_code"], json={"result": fixture["body"]}
            )

        async with (
            httpx.AsyncClient(
                base_url="http://api.test", transport=httpx.MockTransport(mock)
            ) as api,
            AsyncOpenAI(
                api_key="offline",
                base_url="http://llm.test/v1",
                max_retries=0,
                http_client=httpx.AsyncClient(transport=httpx.MockTransport(mock)),
            ) as llm,
        ):
            result = await run(graph, QuoteHarness(llm, api), question, live=False)
        assert prompts == [question]
        assert calls == [result.request_id] * count
        assert result.status == expected, (name, result)
        assert result.metrics.llm_calls == 1
        assert result.metrics.tool_calls == count
        assert (result.metrics.input_tokens, result.metrics.output_tokens) == (10, 2)
        if expected == "completed":
            assert "1,280.50" in result.answer
        print(f"PASS {name:10} {result.status:14} 模型 1 次  工具 {count} 次")
    print(f"{len(cases)}/{len(cases)} 通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--test", action="store_true", help="离线测试（默认）")
    mode.add_argument("--live", metavar="问题", help="登录 customer，发起真实请求")
    args = parser.parse_args()
    if args.live is None:
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"
        if not __debug__:
            raise SystemExit("测试依赖 assert，请关闭 Python 的 -O 优化。")
        asyncio.run(test_cases(build_graph()))
    else:
        asyncio.run(live_query(build_graph(), args.live))
