import logging

from typing import Any

import jwt
import httpx

from fastapi import HTTPException

from pydantic import AnyHttpUrl

from sqlalchemy import select

from mcp.server.fastmcp import FastMCP

from mcp.server.auth.middleware.auth_context import (
    get_access_token,
)

from mcp.server.auth.provider import (
    AccessToken,
    TokenVerifier,
)

from mcp.server.auth.settings import AuthSettings

from mcp.server.fastmcp.exceptions import ToolError

from mcp.types import Tool as MCPTool

from packages.database.session import SessionLocal

from packages.database.models import ReviewTask

from packages.security.mcp_token import (
    ISSUER_URL,
    RESOURCE_URL,
    verify_mcp_token,
)

from packages.services.user_service import UserService

from packages.services.quote_service import QuoteService

from packages.tooling.policy import allowed_tools
from packages.tooling.public_search import PublicSearchRateLimited, search_public, validate_query
from packages.tooling.quota import acquire_public_search
from packages.repositories.agent_repository import AgentRepository

logger = logging.getLogger(__name__)


class EnterpriseTokenVerifier(TokenVerifier):

    async def verify_token(
        self,
        token: str,
    ) -> AccessToken | None:

        try:

            payload = verify_mcp_token(token)

        except jwt.InvalidTokenError:

            return None

        return AccessToken(
            token=token,
            client_id=payload["agent_id"],
            subject=payload["sub"],
            scopes=["mcp:call"],
            expires_at=payload["exp"],
            resource=RESOURCE_URL,
            claims=payload,
        )


async def get_operator():

    token = get_access_token()

    if token is None:

        raise PermissionError("Missing MCP authorization")

    claims = token.claims or {}

    async with SessionLocal() as db:

        try:

            user = await UserService(db).get_principal(claims["sub"])

        except HTTPException:

            raise PermissionError("Account unavailable") from None

    if claims["agent_id"] == "secure-review":
        async with SessionLocal() as db:
            if not await AgentRepository(db).list_enabled(user.tenant_id, agent_id="secure-review"):
                raise PermissionError("Agent unavailable")

    if user.tenant_id != claims["tenant_id"]:

        raise PermissionError("Tenant mismatch")

    agent_id = claims["agent_id"]

    current_tools = allowed_tools(
        user,
        agent_id,
    )

    delegated_tools = set(claims["tools"])

    effective_tools = current_tools & delegated_tools

    return user, agent_id, effective_tools


class EnterpriseFastMCP(FastMCP):

    async def list_tools(self) -> list[MCPTool]:

        tools = await super().list_tools()

        try:

            user, agent_id, allowed = await get_operator()

        except PermissionError:

            return []

        logger.info(
            "MCP tools/list user=%s agent=%s tools=%s",
            user.user_id,
            agent_id,
            sorted(allowed),
        )

        return [tool for tool in tools if tool.name in allowed]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ):

        try:

            user, agent_id, allowed = await get_operator()

        except PermissionError:

            raise ToolError("TOOL_PERMISSION_DENIED") from None

        if name not in allowed:

            raise ToolError("TOOL_PERMISSION_DENIED")

        logger.info(
            "MCP tools/call user=%s agent=%s tool=%s",
            user.user_id,
            agent_id,
            name,
        )

        return await super().call_tool(
            name,
            arguments,
        )


mcp = EnterpriseFastMCP(
    "ip-business-tools",
    token_verifier=EnterpriseTokenVerifier(),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(ISSUER_URL),
        resource_server_url=AnyHttpUrl(RESOURCE_URL),
        required_scopes=[
            "mcp:call",
        ],
        validate_token_resource=True,
    ),
    host="127.0.0.1",
    port=18110,
    stateless_http=True,
    json_response=True,
)


async def execute_quote_tool(
    tool_name: str,
    quote_id: str,
) -> dict[str, Any]:

    user, agent_id, tools = await get_operator()

    if tool_name not in tools:
        raise ToolError("TOOL_PERMISSION_DENIED")

    token = get_access_token()

    request_id = token.claims["jti"]

    async with SessionLocal() as db:

        try:

            result = await QuoteService(db).execute_tool(
                user=user,
                agent_chain=(agent_id,),
                tool_name=tool_name,
                quote_id=quote_id,
                request_id=request_id,
            )

        except HTTPException as exc:

            if exc.status_code == 404:
                raise ToolError("QUOTE_NOT_FOUND") from None

            if exc.status_code == 403:
                raise ToolError("QUOTE_ACCESS_DENIED") from None

            raise ToolError("QUOTE_SERVICE_FAILED") from None

    return result


@mcp.tool()
async def get_quote(
    quote_id: str,
) -> dict[str, Any]:
    """查询指定报价单的客户可见报价信息。"""

    return await execute_quote_tool(
        "get_quote",
        quote_id,
    )


@mcp.tool()
async def get_internal_cost(
    quote_id: str,
) -> dict[str, Any]:
    """查询内部成本，仅供已获授权的内部报价人员使用。"""

    return await execute_quote_tool(
        "get_internal_cost",
        quote_id,
    )


@mcp.tool()
async def get_case_review(
    review_id: str,
) -> dict[str, Any]:
    """查询当前租户知识产权案件关联的审批任务。"""

    user, agent_id, tools = await get_operator()

    if "get_case_review" not in tools:

        raise ToolError("TOOL_PERMISSION_DENIED")

    async with SessionLocal() as db:

        statement = select(
            ReviewTask.id,
            ReviewTask.title,
        ).where(
            ReviewTask.id == review_id,
            ReviewTask.tenant_id == user.tenant_id,
        )

        result = await db.execute(statement)

        record = result.one_or_none()

        if record is None:

            raise ToolError("REVIEW_NOT_FOUND")

        return {
            "review_id": record.id,
            "title": record.title,
        }


async def _public_search(tool: str, query: str, *, publication_date=None, publication_start_date=None, time_zone=None) -> dict:
    user, _, tools = await get_operator()
    if tool not in tools:
        raise ToolError("TOOL_PERMISSION_DENIED")
    try:
        clean = validate_query(query)
    except ValueError:
        raise ToolError("PUBLIC_QUERY_REQUIRED") from None
    try:
        admitted = await acquire_public_search(user.tenant_id, user.user_id)
    except Exception:
        raise ToolError("SEARCH_QUOTA_UNAVAILABLE") from None
    if not admitted:
        raise ToolError("SEARCH_RATE_LIMITED")
    try:
        return await search_public(tool, clean, publication_date=publication_date,
                                   publication_start_date=publication_start_date, time_zone=time_zone)
    except Exception as exc:
        # Log only exception class, never raw query or upstream response.
        def leaves(error):
            if isinstance(error, BaseExceptionGroup):
                return [leaf for child in error.exceptions for leaf in leaves(child)]
            return [error]
        errors = leaves(exc)
        rate = any(isinstance(e, PublicSearchRateLimited) or
                   isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429 for e in errors)
        timed_out = any(isinstance(e, (TimeoutError, httpx.TimeoutException)) for e in errors)
        code = "SEARCH_UPSTREAM_RATE_LIMITED" if rate else "SEARCH_UPSTREAM_TIMEOUT" if timed_out else "SEARCH_UPSTREAM_UNAVAILABLE"
        logger.warning("Public search upstream failed: %s", code)
        raise ToolError(code) from None


@mcp.tool()
async def public_web_search(query: str, publication_date: str | None = None, time_zone: str | None = None,
                            publication_start_date: str | None = None) -> dict[str, Any]:
    """Search public web sources through Exa's remote MCP. No internal data."""
    from datetime import date
    from packages.tooling.public_search import user_timezone

    try:
        day = date.fromisoformat(publication_date) if publication_date else None
        start = date.fromisoformat(publication_start_date) if publication_start_date else None
        if start and (day is None or not 0 <= (day - start).days < 30):
            raise ValueError("Invalid publication window")
        if day is not None:
            user_timezone(time_zone)
    except ValueError:
        raise ToolError("PUBLIC_QUERY_REQUIRED") from None
    return await _public_search("public_web_search", query, publication_date=day, publication_start_date=start, time_zone=time_zone)


@mcp.tool()
async def public_repository_search(query: str) -> dict[str, Any]:
    """Search publicly visible open-source repositories via GitHub API."""
    return await _public_search("public_repository_search", query)


@mcp.tool()
async def public_encyclopedia_search(query: str) -> dict[str, Any]:
    """Search public encyclopedia entries using Wikipedia's public API."""
    return await _public_search("public_encyclopedia_search", query)


def create_app():
    """给 uvicorn --reload 用的 ASGI 工厂，路径仍是 /mcp。"""
    return mcp.streamable_http_app()


if __name__ == "__main__":

    mcp.run(
        transport="streamable-http",
    )
