import asyncio
import json
import os

from contextlib import asynccontextmanager

import httpx

from dotenv import load_dotenv

from mcp import ClientSession

from mcp.client.streamable_http import (
    streamable_http_client,
)

from packages.orchestration.chat_progress import progress_step

load_dotenv()


MCP_URL = os.environ["MCP_RESOURCE_URL"]


@asynccontextmanager
async def connect_mcp(
    token: str,
    *, timeout: float = 15,
):

    async with httpx.AsyncClient(
        headers={
            "Authorization": f"Bearer {token}",
        },
        timeout=httpx.Timeout(timeout),
        follow_redirects=False,
        trust_env=False,  # Internal MCP uses the configured service route, not the system proxy.
    ) as http_client:

        async with streamable_http_client(
            MCP_URL,
            http_client=http_client,
        ) as (read, write, _):

            async with ClientSession(read, write) as client:

                await client.initialize()

                yield client


async def discover_tools(
    client: ClientSession,
):

    with progress_step("tool.discovery", "发现 MCP 工具"):
        async with asyncio.timeout(10):
            response = await client.list_tools()

        return response.tools


async def invoke_tool(
    client: ClientSession,
    name: str,
    arguments: dict,
    *, timeout: float = 15,
):

    with progress_step("mcp.call", "调用 MCP 工具"):
        async with asyncio.timeout(timeout):
            result = await client.call_tool(name, arguments)

        if result.isError:
            messages = [block.text for block in result.content if hasattr(block, "text")]
            raise RuntimeError(" | ".join(messages) or "Tool execution failed")

    if result.structuredContent is not None:
        return result.structuredContent
    # Some MCP servers advertise unstructured TextContent containing JSON.
    if len(result.content) == 1 and getattr(result.content[0], "type", None) == "text":
        raw = result.content[0].text
        if len(raw) <= 32_000:
            try:
                value = json.loads(raw)
                if isinstance(value, dict):
                    return value
            except (ValueError, TypeError):
                pass
    return None
