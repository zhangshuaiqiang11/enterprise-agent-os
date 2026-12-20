import logging

import httpx

from packages.governance.spec_cache import (
    SpecCache,
    TemporaryConfigError,
)

from packages.registry.ai_registry import (
    LoadedReviewSpec,
    NacosAIRegistry,
    RegistryError,
)

logger = logging.getLogger(__name__)


class CachedNacosAIRegistry(NacosAIRegistry):

    def __init__(
        self,
        client: httpx.AsyncClient,
    ):

        super().__init__(client)

        self.review_cache = SpecCache[LoadedReviewSpec](
            ttl_seconds=10,
            max_stale_seconds=0,
            retry_seconds=2,
            max_entries=500,
        )

    async def load_review_spec(
        self,
        name: str,
        version: str,
    ) -> LoadedReviewSpec:

        key = f"{self.namespace}:" f"{name}:" f"{version}"

        async def loader():

            loaded = await super(
                CachedNacosAIRegistry,
                self,
            ).load_review_spec(
                name=name,
                version=version,
            )

            if not loaded.spec.enabled:

                raise RegistryError("AgentSpec disabled")

            return loaded

        try:

            result = await self.review_cache.get(
                key,
                loader,
            )

        except TemporaryConfigError as exc:

            raise RegistryError("Configuration source unavailable") from exc

        logger.info(
            "Spec selected agent=%s "
            "version=%s source=%s "
            "age_seconds=%.3f digest=%s",
            name,
            version,
            result.source,
            result.age_seconds,
            result.value.content_sha256,
        )

        return result.value
