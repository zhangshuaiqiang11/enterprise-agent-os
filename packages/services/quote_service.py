import logging

from fastapi import HTTPException

from sqlalchemy.ext.asyncio import AsyncSession

from packages.security.policy import authorize, effective_permissions

from packages.services.user_service import Principal

from packages.repositories.quote_repository import QuoteRepository

logger = logging.getLogger("uvicorn.error")


# 服务端可信工具注册表
TOOL_ACTIONS = {"get_quote": "quote:read", "get_internal_cost": "quote:cost"}


class QuoteService:

    def __init__(self, db: AsyncSession):

        self.repository = QuoteRepository(db)

    def list_tools(self, user: Principal, agent_chain: tuple[str, ...]) -> list[str]:

        permissions = effective_permissions(user.permissions, agent_chain)

        return [tool for tool, action in TOOL_ACTIONS.items() if action in permissions]

    async def execute_tool(
        self,
        user: Principal,
        agent_chain: tuple[str, ...],
        tool_name: str,
        quote_id: str,
        request_id: str,
    ):

        action = TOOL_ACTIONS.get(tool_name)

        if action is None:

            raise HTTPException(status_code=404, detail="工具不存在")

        attributes = await self.repository.get_access_attributes(
            quote_id=quote_id,
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            action=action,
        )

        if attributes is None:

            logger.warning(
                "request_id=%s user=%s " "resource=%s reason=RESOURCE_NOT_FOUND",
                request_id,
                user.user_id,
                quote_id,
            )

            raise HTTPException(status_code=404, detail="资源不存在")

        decision = authorize(
            user_permissions=user.permissions,
            agent_chain=agent_chain,
            action=action,
            resource_status=attributes.status,
            has_acl=attributes.has_acl,
        )

        logger.info(
            "request_id=%s user=%s tenant=%s "
            "chain=%s action=%s resource=%s "
            "allowed=%s reason=%s",
            request_id,
            user.user_id,
            user.tenant_id,
            agent_chain,
            action,
            quote_id,
            decision.allowed,
            decision.reason,
        )

        if not decision.allowed:

            raise HTTPException(status_code=403, detail="当前操作未获得授权")

        data = await self.repository.read_authorized_data(
            quote_id=quote_id,
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            action=action,
        )

        if data is None:

            raise HTTPException(status_code=404, detail="资源不可用")

        return dict(data)
