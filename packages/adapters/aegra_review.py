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

from packages.security.runtime_token import (
    create_runtime_token,
)

from packages.services.user_service import Principal


class ReviewInput(BaseModel):

    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(
        min_length=1,
        max_length=100,
    )


class AegraReviewAdapter(AgentAdapter):

    def __init__(
        self,
        *,
        console_entry: bool = False,
    ):

        self.console_entry = console_entry

    async def invoke(
        self,
        *,
        client: httpx.AsyncClient,
        user: Principal,
        request: InvokeRequest,
    ) -> InvokeResult:

        payload = ReviewInput.model_validate(request.input)

        base_url = os.environ["AGENT_SERVER_URL"].rstrip("/")

        runtime_token = create_runtime_token(user)

        headers = {
            "Authorization": f"Bearer {runtime_token}",
        }
        metadata = {
            "business_type": "ip_review",
            "review_id": payload.review_id,
            "entry": ("secure-review" if self.console_entry else "configured-review"),
        }

        thread_response = await client.post(
            f"{base_url}/threads",
            headers=headers,
            json={"metadata": metadata},
        )

        thread_response.raise_for_status()

        thread_id = thread_response.json()["thread_id"]

        run_response = await client.post(
            f"{base_url}/threads/{thread_id}/runs/wait",
            headers=headers,
            json={
                "assistant_id": "secure-review",
                "input": payload.model_dump(),
                "context": {
                    "language": request.language,
                    "channel": "agent-gateway",
                },
                "if_not_exists": "reject",
            },
        )

        run_response.raise_for_status()

        result = run_response.json()

        if "__error__" in result:
            raise RuntimeError("Aegra execution failed")

        state_response = await client.get(
            f"{base_url}/threads/{thread_id}/state",
            headers=headers,
        )

        state_response.raise_for_status()

        state = state_response.json()

        values = state.get("values") or {}

        next_nodes = state.get("next") or []

        if "human_review" in next_nodes:

            return InvokeResult(
                agent_id="secure-review",
                status="waiting_input",
                thread_id=thread_id,
                output={
                    "review_id": values.get("review_id"),
                    "phase": values.get("phase"),
                    "language": values.get("language"),
                },
            )

        if values.get("phase") != "completed":
            raise RuntimeError("Unexpected Aegra state")

        return InvokeResult(
            agent_id="secure-review",
            status="completed",
            thread_id=thread_id,
            output={
                "review_id": values.get("review_id"),
                "phase": values.get("phase"),
                "decision": values.get("decision"),
            },
        )
