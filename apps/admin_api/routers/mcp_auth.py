from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)

from fastapi.responses import JSONResponse

from packages.security.auth import get_current_user

from packages.security.mcp_token import (
    create_mcp_token,
)

from packages.services.user_service import Principal

from packages.tooling.policy import AGENT_TOOLS

router = APIRouter(
    prefix="/api/v1/lab/mcp",
    tags=["MCP Authorization Lab"],
)


LAB_TENANT_AGENTS = {
    "shenzhen": {
        "customer-service",
        "pricing-agent",
        "secure-review",
    },
    "shanghai": {
        "customer-service",
        "secure-review",
    },
}


@router.post("/{agent_id}/token")
async def issue_mcp_token(
    agent_id: str,
    user: Principal = Depends(get_current_user),
):

    tenant_agents = LAB_TENANT_AGENTS.get(
        user.tenant_id,
        set(),
    )

    if agent_id not in AGENT_TOOLS or (agent_id not in tenant_agents and agent_id != "public-research"):

        raise HTTPException(
            status_code=404,
            detail="Agent unavailable",
        )

    try:

        token = create_mcp_token(
            user,
            agent_id,
            lifetime_seconds=120 if agent_id == "public-research" else 300,
        )

    except PermissionError:

        raise HTTPException(
            status_code=403,
            detail="MCP permission denied",
        ) from None

    return JSONResponse(
        content={
            "access_token": token,
            "token_type": "bearer",
            "expires_in": 120 if agent_id == "public-research" else 300,
        },
        headers={
            "Cache-Control": "no-store",
        },
    )


@router.get("/tools")
async def discover_mcp_catalog(user: Principal = Depends(get_current_user)):
    """List tools actually advertised under the current principal's delegated token."""
    import asyncio
    from packages.tooling.policy import allowed_tools
    from packages.tooling.client import connect_mcp, discover_tools

    agents = sorted(LAB_TENANT_AGENTS.get(user.tenant_id, set()) | {"public-research"})

    async def discover(agent_id):
        if not allowed_tools(user, agent_id):
            return None
        try:
            token = create_mcp_token(user, agent_id, lifetime_seconds=120)
            async with asyncio.timeout(12):
                async with connect_mcp(token) as client:
                    tools = await discover_tools(client)
            return {"agent_id": agent_id, "status": "available", "tools": [
                {"name": tool.name, "description": tool.description or "",
                 "input_schema": tool.inputSchema}
                for tool in tools
            ]}
        except Exception:
            return {"agent_id": agent_id, "status": "unavailable", "tools": []}

    rows = await asyncio.gather(*(discover(agent) for agent in agents))
    items = [row for row in rows if row is not None]
    return {"items": items, "total": sum(len(row["tools"]) for row in items)}
