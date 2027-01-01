import asyncio
import logging

import httpx

from fastapi import HTTPException

from pydantic import ValidationError

from packages.adapters.base import (
    InvokeRequest,
    InvokeResult,
)
from packages.governance.rollout import (
    choose_version,
)

from packages.adapters.registry import (
    resolve_binding,
)

from packages.database.session import SessionLocal

from packages.repositories.agent_repository import (
    AgentRepository,
)

from packages.repositories.user_repository import (
    UserRepository,
)

from packages.services.user_service import Principal

from packages.adapters.registry import (
    get_required_permissions,
    resolve_binding,
)

from packages.registry.ai_registry import (
    NacosAIRegistry,
)

logger = logging.getLogger(__name__)


class AgentService:

    async def discover(
        self,
        user: Principal,
        capability: str | None = None,
    ) -> list[dict]:

        async with SessionLocal() as db:

            repository = AgentRepository(db)

            agents = await repository.list_enabled(
                tenant_id=user.tenant_id,
                capability=capability,
            )

        result = []

        for agent in agents:
            if agent.binding == "governed-composition-v1":
                from packages.governance.assets import authorized_release
                async with SessionLocal() as db:
                    try:
                        await authorized_release(db,user,agent.id)
                    except HTTPException:
                        continue
                result.append({"id":agent.id,"name":agent.name,"description":agent.description,
                               "capability":agent.capability,"version":agent.version})
                continue

            required_permissions = get_required_permissions(
                agent.id,
                agent.protocol,
                agent.binding,
            )

            if required_permissions is None:
                continue

            if not required_permissions.issubset(user.permissions):
                continue

            result.append(
                {
                    "id": agent.id,
                    "name": agent.name,
                    "description": agent.description,
                    "capability": agent.capability,
                    "version": agent.version,
                }
            )

        return result

    async def invoke(
        self,
        *,
        client: httpx.AsyncClient,
        registry: NacosAIRegistry,
        user: Principal,
        agent_id: str,
        request: InvokeRequest,
        request_id: str,
    ) -> InvokeResult:

        async with SessionLocal() as db:

            repository = AgentRepository(db)

            agents = await repository.list_enabled(
                tenant_id=user.tenant_id,
                agent_id=agent_id,
            )

        if not agents:

            raise HTTPException(
                status_code=404,
                detail="Agent unavailable",
            )

        agent = agents[0]

        if agent.binding == "governed-composition-v1":
            from packages.governance.asset_runtime import invoke
            text = request.input.get("text")
            if set(request.input) != {"text"} or not isinstance(text,str) or not text.strip() or len(text)>2000:
                raise HTTPException(422,"请输入有效任务文本")
            output = await invoke(user,agent_id,text.strip(),request_id)
            return InvokeResult(agent_id=agent_id,status=output["outcome"],output=output)

        decision = choose_version(
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            agent_id=agent.id,
            stable_version=agent.version,
            candidate_version=agent.candidate_version,
            canary_percent=agent.canary_percent,
        )

        logger.info(
            "Agent rollout request_id=%s "
            "tenant=%s agent=%s "
            "channel=%s bucket=%s version=%s",
            request_id,
            user.tenant_id,
            agent.id,
            decision.channel,
            decision.bucket,
            decision.version,
        )

        binding = resolve_binding(
            agent.id,
            agent.protocol,
            agent.binding,
            version=decision.version,
            registry=registry,
        )

        if binding is None:

            raise HTTPException(
                status_code=503,
                detail="Agent binding unavailable",
            )

        if not binding.required_permissions.issubset(user.permissions):

            raise HTTPException(
                status_code=403,
                detail="Agent invocation denied",
            )

        if agent.id == "secure-review" or agent.binding == "alias-secure-review":

            review_id = request.input.get("review_id")

            if not isinstance(review_id, str) or not review_id.strip():

                raise HTTPException(
                    status_code=422,
                    detail="请提供审批单号",
                )

            async with SessionLocal() as db:

                task = await UserRepository(db).get_review(
                    review_id.strip(),
                    user.tenant_id,
                )

            if task is None:

                raise HTTPException(
                    status_code=404,
                    detail="审批任务不存在",
                )

        logger.info(
            "Agent invocation request_id=%s " "tenant=%s user=%s agent=%s version=%s",
            request_id,
            user.tenant_id,
            user.user_id,
            agent.id,
            decision.version,
        )

        try:

            async with asyncio.timeout(60):

                result = await binding.adapter.invoke(
                    client=client,
                    user=user,
                    request=request,
                )

                return result

        except ValidationError:

            raise HTTPException(
                status_code=422,
                detail="Invalid agent input",
            ) from None

        except LookupError:

            raise HTTPException(
                status_code=404,
                detail="业务单不存在",
            ) from None

        except (
            TimeoutError,
            httpx.TimeoutException,
        ):

            raise HTTPException(
                status_code=504,
                detail="Agent execution timeout",
            ) from None

        except httpx.HTTPStatusError as exc:

            status = exc.response.status_code

            if agent.protocol == "aegra" and status in {403, 404}:

                raise HTTPException(
                    status_code=status,
                    detail="Runtime access denied",
                ) from None

            if status == 504:

                raise HTTPException(
                    status_code=504,
                    detail="Upstream agent timeout",
                ) from None

            logger.warning(
                "Upstream HTTP failure " "request_id=%s agent=%s status=%s",
                request_id,
                agent.id,
                status,
            )

            raise HTTPException(
                status_code=502,
                detail="Agent upstream failure",
            ) from None

        except httpx.RequestError:

            raise HTTPException(
                status_code=503,
                detail="Agent service unavailable",
            ) from None

        except (
            RuntimeError,
            ValueError,
            KeyError,
            AttributeError,
            TypeError,
        ):

            logger.warning(
                "Invalid agent result " "request_id=%s agent=%s",
                request_id,
                agent.id,
            )

            raise HTTPException(
                status_code=502,
                detail="Agent execution failed",
            ) from None
