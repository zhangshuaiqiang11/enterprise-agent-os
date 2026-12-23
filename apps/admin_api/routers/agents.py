from apps.admin_api.routers.studio import observed
from contextlib import asynccontextmanager

import httpx

from packages.registry.ai_registry import (
    NacosAIRegistry,
)
from fastapi import (
    APIRouter,
    Depends,
    Request,
)
from packages.registry.cached_registry import (
    CachedNacosAIRegistry,
)
from packages.adapters.base import (
    InvokeRequest,
    InvokeResult,
)

from packages.security.auth import get_current_user

from packages.services.agent_service import AgentService

from packages.services.user_service import Principal


@asynccontextmanager
async def agent_lifespan(app):

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(
            50.0,
            connect=3.0,
            pool=5.0,
        ),
        limits=httpx.Limits(
            max_connections=50,
            max_keepalive_connections=20,
        ),
        follow_redirects=False,
        trust_env=False,
    ) as client:

        app.state.agent_http = client

        app.state.ai_registry = CachedNacosAIRegistry(client)

        yield


router = APIRouter(
    prefix="/api/v1/agents",
    tags=["Agent Gateway"],
    lifespan=agent_lifespan,
)


@router.get("")
async def discover_agents(
    capability: str | None = None,
    user: Principal = Depends(get_current_user),
):

    service = AgentService()

    items = await service.discover(
        user=user,
        capability=capability,
    )

    return {
        "total": len(items),
        "items": items,
    }


@router.post(
    "/{agent_id}/invoke",
    response_model=InvokeResult,
)
async def invoke_agent(
    agent_id: str,
    body: InvokeRequest,
    request: Request,
    user: Principal = Depends(get_current_user),
):

    service = AgentService()

    async def execute():

        return await service.invoke(
            client=request.app.state.agent_http,
            registry=request.app.state.ai_registry,
            user=user,
            agent_id=agent_id,
            request=body,
            request_id=getattr(
                request.state,
                "request_id",
                "unknown",
            ),
        )

    return await observed(
        request=request,
        user=user,
        agent=agent_id,
        invoke=execute,
        payload=body.input,
        language=body.language,
    )
