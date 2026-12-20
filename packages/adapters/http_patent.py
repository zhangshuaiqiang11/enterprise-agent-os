import os

import httpx

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from packages.adapters.base import (
    AgentAdapter,
    InvokeRequest,
    InvokeResult,
)

from packages.services.user_service import Principal


class PatentInput(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    topic: str = Field(
        min_length=5,
        max_length=2000,
    )


class HttpPatentAdapter(AgentAdapter):

    async def invoke(
        self,
        *,
        client: httpx.AsyncClient,
        user: Principal,
        request: InvokeRequest,
    ) -> InvokeResult:

        payload = PatentInput.model_validate(request.input)

        base_url = os.environ["PATENT_AGENT_URL"].rstrip("/")

        response = await client.post(
            f"{base_url}/v1/plan",
            headers={
                "X-Service-Key": os.environ["PATENT_AGENT_SERVICE_KEY"],
            },
            json=payload.model_dump(),
        )

        response.raise_for_status()

        data = response.json()

        plan = data.get("plan")

        if not isinstance(plan, str) or not plan.strip():
            raise RuntimeError("Invalid patent agent response")

        return InvokeResult(
            agent_id="patent-planner",
            status="completed",
            output={
                "plan": plan,
                "model": data.get("model"),
            },
            usage=data.get("usage") or {},
        )
