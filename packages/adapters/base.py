from abc import ABC, abstractmethod

from typing import Any, Literal

import httpx

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from packages.services.user_service import Principal


class InvokeRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
    )

    input: dict[str, Any]

    language: Literal[
        "zh-CN",
        "en-US",
    ] = "zh-CN"


class InvokeResult(BaseModel):

    agent_id: str

    status: Literal[
        "completed",
        "waiting_input",
        "partial",
        "failed",
    ]

    thread_id: str | None = None

    run_id: str | None = None

    output: dict[str, Any] = Field(default_factory=dict)

    usage: dict[str, Any] = Field(default_factory=dict)


class AgentAdapter(ABC):

    @abstractmethod
    async def invoke(
        self,
        *,
        client: httpx.AsyncClient,
        user: Principal,
        request: InvokeRequest,
    ) -> InvokeResult: ...
