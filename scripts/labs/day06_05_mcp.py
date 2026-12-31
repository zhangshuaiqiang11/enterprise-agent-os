"""Day06/05 真实 MCP 只读稳定性测试。

直接运行：uv run python -m scripts.labs.day06_05_mcp
给其他脚本配好 EVAL_MCP_* 变量：uv run python -m scripts.labs.day06_05_mcp -- python -
"""

import asyncio
import json
import math
import os
import sys
import time

from packages.tooling.client import MCP_URL, connect_mcp, discover_tools
from scripts.test_mcp_permissions import get_mcp_token

ROUNDS = 20


def prepare_env():
    os.environ.setdefault("EVAL_MCP_URL", MCP_URL)
    os.environ.setdefault("EVAL_MCP_TOOL", "get_quote")
    os.environ.setdefault("EVAL_MCP_ARGUMENTS", json.dumps({"quote_id": "quote-001"}))

    # 令牌每次现换，只留在进程环境里
    if not os.getenv("EVAL_MCP_TOKEN"):
        os.environ["EVAL_MCP_TOKEN"] = asyncio.run(
            get_mcp_token("advisor", "LAB_ADVISOR_PASSWORD", "customer-service")
        )


async def main():
    tool = os.environ["EVAL_MCP_TOOL"]
    arguments = json.loads(os.environ["EVAL_MCP_ARGUMENTS"])

    samples = []
    successful = 0

    async with connect_mcp(os.environ["EVAL_MCP_TOKEN"]) as client:
        tools = await discover_tools(client)
        print("url:", MCP_URL)
        print("tools:", sorted(t.name for t in tools))

        for _ in range(ROUNDS):
            started = time.perf_counter()
            async with asyncio.timeout(15):
                result = await client.call_tool(tool, arguments)
            samples.append((time.perf_counter() - started) * 1000)

            if result.isError:
                print("error:", result.content)
            else:
                successful += 1

    if not result.isError:
        print("last result:", result.structuredContent)

    ordered = sorted(samples)
    p95_index = math.ceil(len(ordered) * 0.95) - 1

    print({
        "total": len(samples),
        "successful": successful,
        "success_rate": successful / len(samples),
        "p95_ms": round(ordered[p95_index], 2),
    })

    return 0 if successful == len(samples) else 1


if __name__ == "__main__":
    prepare_env()

    command = sys.argv[1:]
    if command[:1] == ["--"]:
        command = command[1:]

    if command:
        os.execvp(command[0], command)

    raise SystemExit(asyncio.run(main()))
