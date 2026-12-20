from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)


class ReviewRuntimeSpec(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
    )

    schema_version: Literal["1.0"]

    agent_id: str = Field(
        min_length=3,
        max_length=64,
        pattern=r"^review-[a-z0-9-]+$",
    )

    runtime_template: Literal["aegra-review-v1"]

    graph_id: Literal["secure-review"]

    language: Literal[
        "zh-CN",
        "en-US",
    ]

    timeout_seconds: int = Field(
        ge=5,
        le=60,
    )

    enabled: bool
