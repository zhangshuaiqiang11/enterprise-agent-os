import asyncio
import os

from contextlib import asynccontextmanager

import httpx

from dotenv import load_dotenv

from mcp import ClientSession

from mcp.client.streamable_http import (
    streamable_http_client,
)

load_dotenv()


MCP_URL = os.environ["MCP_RESOURCE_URL"]


@asynccontextmanager
async def connect_mcp(
    token: str,
):

    async with httpx.AsyncClient(
        headers={
            "Authorization": f"Bearer {token}",
        },
        timeout=httpx.Timeout(15.0),
        follow_redirects=False,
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

    async with asyncio.timeout(10):

        response = await client.list_tools()

        return response.tools


async def invoke_tool(
    client: ClientSession,
    name: str,
    arguments: dict,
):

    async with asyncio.timeout(15):

        result = await client.call_tool(
            name,
            arguments,
        )

    if result.isError:

        messages = [block.text for block in result.content if hasattr(block, "text")]

        raise RuntimeError(" | ".join(messages) or "Tool execution failed")

    return result.structuredContent
