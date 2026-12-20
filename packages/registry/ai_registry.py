import asyncio
import json
import os
import time

from dataclasses import dataclass
from hashlib import sha256

import httpx

from dotenv import load_dotenv

from pydantic import ValidationError

from packages.governance.spec_cache import (
    TemporaryConfigError,
)
from packages.registry.runtime_spec import (
    ReviewRuntimeSpec,
)

load_dotenv()


class RegistryError(RuntimeError):
    pass


@dataclass(frozen=True)
class LoadedReviewSpec:

    spec: ReviewRuntimeSpec

    requested_version: str

    content_sha256: str


class NacosAIRegistry:

    def __init__(
        self,
        client: httpx.AsyncClient,
    ):

        self.client = client

        self.base_url = os.getenv(
            "NACOS_BASE_URL",
            "http://127.0.0.1:18848",
        ).rstrip("/")

        self.namespace = os.getenv(
            "NACOS_NAMESPACE",
            "public",
        )

        self.username = os.environ["NACOS_USERNAME"]

        self.password = os.environ["NACOS_PASSWORD"]

        self._token: str | None = None

        self._expires_at = 0.0

        self._login_lock = asyncio.Lock()

    async def _get_token(self) -> str:

        if self._token and time.monotonic() < self._expires_at:
            return self._token

        async with self._login_lock:

            if self._token and time.monotonic() < self._expires_at:
                return self._token

            response = await self.client.post(
                f"{self.base_url}/nacos/v3/auth/user/login",
                data={
                    "username": self.username,
                    "password": self.password,
                },
                timeout=5.0,
            )

            if response.status_code != 200:
                raise RegistryError(f"Nacos login failed: " f"{response.status_code}")

            data = response.json()

            token = data.get("accessToken")

            if not token:
                raise RegistryError("Nacos access token missing")

            ttl = int(data.get("tokenTtl", 1800))

            self._token = token

            self._expires_at = time.monotonic() + max(0, ttl - 60)

            return token

    async def _get(
        self,
        path: str,
        params: dict,
    ) -> dict:

        for attempt in range(2):

            token = await self._get_token()

            response = await self.client.get(
                f"{self.base_url}{path}",
                params=params,
                headers={
                    "Authorization": f"Bearer {token}",
                },
                timeout=5.0,
            )

            if response.status_code == 401 and attempt == 0:

                self._token = None
                self._expires_at = 0

                continue
            if response.status_code in {
                500,
                502,
                503,
                504,
            }:

                raise TemporaryConfigError(
                    f"Nacos temporary failure: " f"{response.status_code}"
                )
            if response.status_code != 200:

                raise RegistryError(f"Nacos HTTP {response.status_code}")

            body = response.json()

            if body.get("code") != 0:

                raise RegistryError(f"Nacos error code: " f"{body.get('code')}")

            return body

        raise RegistryError("Nacos authentication failed")

    async def search_specs(
        self,
        keyword: str = "",
    ):

        body = await self._get(
            "/nacos/v3/client/ai/agentspecs/search",
            {
                "namespaceId": self.namespace,
                "keyword": keyword,
                "pageNo": 1,
                "pageSize": 20,
            },
        )

        return body["data"]

    async def get_raw_spec(
        self,
        name: str,
        version: str | None = None,
    ) -> dict:

        params = {
            "namespaceId": self.namespace,
            "name": name,
        }

        if version:
            params["version"] = version

        body = await self._get(
            "/nacos/v3/client/ai/agentspecs",
            params,
        )

        data = body.get("data")

        if not isinstance(data, dict):
            raise RegistryError("Invalid AgentSpec response")

        return data

    async def load_review_spec(
        self,
        name: str,
        version: str,
    ) -> LoadedReviewSpec:

        if not version:
            raise RegistryError("Explicit AgentSpec version required")

        try:

            data = await self.get_raw_spec(
                name=name,
                version=version,
            )

            if data.get("name") != name:
                raise RegistryError("AgentSpec name mismatch")

            namespace = data.get("namespaceId")

            if namespace in ("", None):
                namespace = "public"

            if namespace != self.namespace:
                raise RegistryError("AgentSpec namespace mismatch")

            returned_version = data.get("version")

            if returned_version is not None and str(returned_version) != version:
                raise RegistryError("AgentSpec version mismatch")

            content = data.get("content")

            if not isinstance(content, str):
                raise RegistryError("AgentSpec content missing")

            spec = ReviewRuntimeSpec.model_validate_json(content)

            if spec.agent_id != name:
                raise RegistryError("Agent ID mismatch")

            digest = sha256(content.encode("utf-8")).hexdigest()

            return LoadedReviewSpec(
                spec=spec,
                requested_version=version,
                content_sha256=digest,
            )
        except (
            httpx.TimeoutException,
            httpx.NetworkError,
        ) as exc:

            raise TemporaryConfigError("Nacos network unavailable") from exc
        except (
            httpx.HTTPError,
            ValidationError,
            json.JSONDecodeError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:

            raise RegistryError("AgentSpec could not be loaded or validated") from exc
