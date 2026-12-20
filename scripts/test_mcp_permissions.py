import asyncio
import os

import httpx

from dotenv import load_dotenv

from packages.tooling.client import (
    connect_mcp,
    discover_tools,
    invoke_tool,
)

load_dotenv()


ADMIN_URL = "http://127.0.0.1:18000"


async def get_mcp_token(
    username: str,
    password_env: str,
    agent_id: str,
) -> str:

    async with httpx.AsyncClient(
        timeout=15,
        trust_env=False,
    ) as client:

        login = await client.post(
            f"{ADMIN_URL}/api/v1/auth/login",
            json={
                "username": username,
                "password": os.environ[password_env],
            },
        )

        login.raise_for_status()

        admin_token = login.json()["access_token"]

        response = await client.post(
            f"{ADMIN_URL}/api/v1/lab/mcp/" f"{agent_id}/token",
            headers={
                "Authorization": f"Bearer {admin_token}",
            },
        )

        response.raise_for_status()

        return response.json()["access_token"]


async def expect_denied(
    client,
    tool_name: str,
    arguments: dict,
    expected_error: str,
):

    result = await client.call_tool(
        tool_name,
        arguments,
    )

    message = " ".join(block.text for block in result.content if hasattr(block, "text"))

    if not result.isError:
        raise AssertionError(f"{tool_name} should be denied")

    if expected_error not in message:
        raise AssertionError(f"Unexpected error: {message}")

    print(f"PASS | {tool_name} | {expected_error}")


async def main():

    print("\n=== 1. Customer Service Agent ===")

    token = await get_mcp_token(
        "advisor",
        "LAB_ADVISOR_PASSWORD",
        "customer-service",
    )

    async with connect_mcp(token) as client:

        tools = await discover_tools(client)

        names = {tool.name for tool in tools}

        print("Available tools:", sorted(names))

        for tool in tools:
            print("Tool:", tool.name)
            print("Schema:", tool.inputSchema)

        assert names == {"get_quote"}

        quote = await invoke_tool(
            client,
            "get_quote",
            {
                "quote_id": "quote-001",
            },
        )

        print("Quote:", quote)

        await expect_denied(
            client,
            "get_internal_cost",
            {
                "quote_id": "quote-001",
            },
            "TOOL_PERMISSION_DENIED",
        )

    print("\n=== 2. Pricing Agent ===")

    token = await get_mcp_token(
        "advisor",
        "LAB_ADVISOR_PASSWORD",
        "pricing-agent",
    )

    async with connect_mcp(token) as client:

        tools = await discover_tools(client)

        names = {tool.name for tool in tools}

        print("Available tools:", sorted(names))

        assert names == {
            "get_quote",
            "get_internal_cost",
        }

        cost = await invoke_tool(
            client,
            "get_internal_cost",
            {
                "quote_id": "quote-001",
            },
        )

        print("Internal cost:", cost)

    print("\n=== 3. Review Agent ===")

    token = await get_mcp_token(
        "advisor",
        "LAB_ADVISOR_PASSWORD",
        "secure-review",
    )

    async with connect_mcp(token) as client:

        tools = await discover_tools(client)

        names = {tool.name for tool in tools}

        print("Available tools:", sorted(names))

        assert names == {"get_case_review"}

        review = await invoke_tool(
            client,
            "get_case_review",
            {
                "review_id": "review-001",
            },
        )

        print("Review:", review)

        await expect_denied(
            client,
            "get_case_review",
            {
                "review_id": "review-002",
            },
            "REVIEW_NOT_FOUND",
        )

    print("\n=== 4. Resource ACL ===")

    token = await get_mcp_token(
        "customer",
        "LAB_CUSTOMER_PASSWORD",
        "customer-service",
    )

    async with connect_mcp(token) as client:

        await expect_denied(
            client,
            "get_quote",
            {
                "quote_id": "quote-002",
            },
            "QUOTE_ACCESS_DENIED",
        )

        await expect_denied(
            client,
            "get_quote",
            {
                "quote_id": "quote-003",
            },
            "QUOTE_NOT_FOUND",
        )

    print("\nAll MCP permission tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
