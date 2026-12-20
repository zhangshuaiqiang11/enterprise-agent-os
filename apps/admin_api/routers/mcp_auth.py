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

    if agent_id not in AGENT_TOOLS or agent_id not in tenant_agents:

        raise HTTPException(
            status_code=404,
            detail="Agent unavailable",
        )

    try:

        token = create_mcp_token(
            user,
            agent_id,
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
            "expires_in": 60 * 24 * 60 * 60,
        },
        headers={
            "Cache-Control": "no-store",
        },
    )
