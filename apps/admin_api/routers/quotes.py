from typing import Literal

from fastapi import APIRouter, Depends, Request

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.session import get_db

from packages.security.auth import get_current_user

from packages.services.user_service import Principal

from packages.services.quote_service import QuoteService

router = APIRouter(prefix="/api/v1/quotes", tags=["Agent 权限实验"])


# 服务端固定两种业务入口
CUSTOMER_CHAIN = ("customer-service", "pricing-agent")

INTERNAL_CHAIN = ("pricing-agent",)


@router.get("/customer/tools")
async def customer_tools(
    user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):

    service = QuoteService(db)

    return {
        "agent_chain": CUSTOMER_CHAIN,
        "tools": service.list_tools(user, CUSTOMER_CHAIN),
    }


@router.get("/internal/tools")
async def internal_tools(
    user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):

    service = QuoteService(db)

    return {
        "agent_chain": INTERNAL_CHAIN,
        "tools": service.list_tools(user, INTERNAL_CHAIN),
    }


@router.get("/customer/{quote_id}/{tool_name}")
async def customer_execute(
    quote_id: str,
    tool_name: Literal["get_quote", "get_internal_cost"],
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    service = QuoteService(db)

    return await service.execute_tool(
        user=user,
        agent_chain=CUSTOMER_CHAIN,
        tool_name=tool_name,
        quote_id=quote_id,
        request_id=request.state.request_id,
    )


@router.get("/internal/{quote_id}/{tool_name}")
async def internal_execute(
    quote_id: str,
    tool_name: Literal["get_quote", "get_internal_cost"],
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    service = QuoteService(db)

    return await service.execute_tool(
        user=user,
        agent_chain=INTERNAL_CHAIN,
        tool_name=tool_name,
        quote_id=quote_id,
        request_id=request.state.request_id,
    )
