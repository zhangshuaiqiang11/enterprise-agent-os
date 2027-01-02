from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from packages.governance.model_limits import DEEPSEEK_MAX_OUTPUT_TOKENS


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelConfig(StrictModel):

    name: str
    temperature: float = Field(ge=0, le=2)
    max_tokens: int = Field(gt=0, le=DEEPSEEK_MAX_OUTPUT_TOKENS)


class PromptConfig(StrictModel):

    version: str
    system: str = Field(min_length=1)


class RuntimeConfig(StrictModel):

    strategy: Literal[
        "react",
        "plan_and_execute",
        "supervisor",
    ]

    max_steps: int = Field(ge=1, le=100)

    timeout_seconds: int = Field(
        ge=1,
        le=600,
    )


class MemoryConfig(StrictModel):

    enabled: bool = False


class SecurityConfig(StrictModel):

    require_approval_for: list[str] = Field(default_factory=list)


class AgentSpec(StrictModel):

    agent_id: str
    name: str
    version: str
    enabled: bool

    model: ModelConfig
    prompt: PromptConfig
    runtime: RuntimeConfig

    tools: list[str] = Field(default_factory=list)

    memory: MemoryConfig
    security: SecurityConfig
