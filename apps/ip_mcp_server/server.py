import logging

from typing import Any

import jwt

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


def create_app():
    """给 uvicorn --reload 用的 ASGI 工厂，路径仍是 /mcp。"""
    return mcp.streamable_http_app()


if __name__ == "__main__":

    mcp.run(
        transport="streamable-http",
    )
