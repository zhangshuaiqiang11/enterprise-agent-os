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

    def inspect_role(
        self,
        user: Principal,
        agent_chain: tuple[str, ...],
        tool_name: str,
    ):
        """意图确定后立刻检查角色和调用链。这时还没有报价号，不做 ABAC/ACL。"""

        action = TOOL_ACTIONS.get(tool_name)

        if action is None:
            raise HTTPException(status_code=404, detail="工具不存在")

        layers = []

        if "agent:invoke" not in user.permissions:
            layers.append(
                {
                    "layer": "RBAC",
                    "allowed": False,
                    "reason": "AGENT_ACCESS_DENIED",
                    "detail": "当前账号没有调用 Agent 的权限",
                }
            )
            return {"allowed": False, "layers": layers}

        if action not in user.permissions:
            layers.append(
                {
                    "layer": "RBAC",
                    "allowed": False,
                    "reason": "RBAC_DENIED",
                    "detail": f"当前角色没有 {action} 权限",
                }
            )
            return {"allowed": False, "layers": layers}

        permissions = effective_permissions(user.permissions, agent_chain)

        if action not in permissions:
            layers.append(
                {
                    "layer": "RBAC",
                    "allowed": False,
                    "reason": "AGENT_SCOPE_DENIED",
                    "detail": "当前 Agent 调用链不允许这项操作",
                }
            )
            return {"allowed": False, "layers": layers}

        layers.append(
            {
                "layer": "RBAC",
                "allowed": True,
                "reason": "ALLOW",
                "detail": f"当前角色和调用链都允许 {action}",
            }
        )
        return {"allowed": True, "layers": layers}

    async def inspect_resource(
        self,
        user: Principal,
        tool_name: str,
        quote_id: str,
        request_id: str,
    ):
        """有了报价号之后，再检查资源属性和授权名单。"""

        action = TOOL_ACTIONS.get(tool_name)

        if action is None:
            raise HTTPException(status_code=404, detail="工具不存在")

        layers = []
        attributes = await self.repository.get_access_attributes(
            quote_id=quote_id,
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            action=action,
        )

        if attributes is None:
            logger.warning(
                "request_id=%s user=%s resource=%s reason=RESOURCE_NOT_FOUND",
                request_id,
                user.user_id,
                quote_id,
            )
            layers.append(
                {
                    "layer": "ABAC",
                    "allowed": False,
                    "reason": "RESOURCE_TENANT_DENIED",
                    "detail": "报价不属于当前事业部或不存在",
                }
            )
            return {"allowed": False, "layers": layers}

        if attributes.status != "published":
            layers.append(
                {
                    "layer": "ABAC",
                    "allowed": False,
                    "reason": "RESOURCE_STATUS_DENIED",
                    "detail": "报价当前不是已发布状态",
                }
            )
            return {"allowed": False, "layers": layers}

        layers.append(
            {
                "layer": "ABAC",
                "allowed": True,
                "reason": "ALLOW",
                "detail": "报价属于当前事业部，且状态为已发布",
            }
        )

        if not attributes.has_acl:
            layers.append(
                {
                    "layer": "ACL",
                    "allowed": False,
                    "reason": "ACL_DENIED",
                    "detail": "当前账号不在这张报价的授权名单里",
                }
            )
            return {"allowed": False, "layers": layers}

        layers.append(
            {
                "layer": "ACL",
                "allowed": True,
                "reason": "ALLOW",
                "detail": "当前账号在这张报价的授权名单里",
            }
        )
        return {"allowed": True, "layers": layers}

    async def inspect_tool(
        self,
        user: Principal,
        agent_chain: tuple[str, ...],
        tool_name: str,
        quote_id: str | None,
        request_id: str,
    ):
        """只做授权判断，不读业务数据。没走到的层不返回。"""

        role = self.inspect_role(user, agent_chain, tool_name)
        if not role["allowed"] or not quote_id:
            return role

        resource = await self.inspect_resource(
            user=user,
            tool_name=tool_name,
            quote_id=quote_id,
            request_id=request_id,
        )
        layers = role["layers"] + resource["layers"]
        return {"allowed": resource["allowed"], "layers": layers}
