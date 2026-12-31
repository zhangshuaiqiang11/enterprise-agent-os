import asyncio
import logging

import httpx

from fastapi import HTTPException

from packages.adapters.base import (
    AgentAdapter,
    InvokeRequest,
    InvokeResult,
)

from packages.adapters.aegra_review import (
    AegraReviewAdapter,
)

from packages.registry.ai_registry import (
    NacosAIRegistry,
    RegistryError,
)

from packages.services.user_service import Principal
from packages.orchestration.chat_progress import progress_step

logger = logging.getLogger(__name__)


class ConfiguredReviewAdapter(AgentAdapter):

    def __init__(
        self,
        *,
        agent_id: str,
        version: str,
        registry: NacosAIRegistry,
    ):

        self.agent_id = agent_id

        self.version = version

        self.registry = registry

        self.delegate = AegraReviewAdapter()

    async def invoke(
        self,
        *,
        client: httpx.AsyncClient,
        user: Principal,
        request: InvokeRequest,
    ) -> InvokeResult:

        try:

            with progress_step("config", "读取 Agent 配置"):
                loaded = await self.registry.load_review_spec(
                    name=self.agent_id,
                    version=self.version,
                )

        except RegistryError:

            logger.warning(
                "AgentSpec unavailable agent=%s version=%s",
                self.agent_id,
                self.version,
            )

            raise HTTPException(
                status_code=503,
                detail="Agent configuration unavailable",
            ) from None

        spec = loaded.spec

        if not spec.enabled:

            raise HTTPException(
                status_code=503,
                detail="Agent configuration disabled",
            )

        logger.info(
            "AgentSpec selected agent=%s " "version=%s digest=%s language=%s",
            spec.agent_id,
            loaded.requested_version,
            loaded.content_sha256,
            spec.language,
        )

        configured_request = InvokeRequest(
            input=request.input,
            language=spec.language,
        )

        async with asyncio.timeout(spec.timeout_seconds):

            result = await self.delegate.invoke(
                client=client,
                user=user,
                request=configured_request,
            )

        return InvokeResult(
            agent_id=spec.agent_id,
            status=result.status,
            thread_id=result.thread_id,
            output={
                **result.output,
                "spec_version": loaded.requested_version,
                "spec_sha256": loaded.content_sha256,
            },
            usage=result.usage,
        )
