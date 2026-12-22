from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentDecision(BaseModel):
    """模型可以提出的业务动作。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "get_quote",
        "ask_user",
        "unsupported",
    ]

    quote_id: str | None = Field(
        default=None,
        pattern=r"^quote-[0-9]{3}$",
    )


class ExecutionMetrics(BaseModel):
    """单次任务的运行指标。"""

    llm_calls: int = 0
    tool_calls: int = 0

    input_tokens: int = 0
    output_tokens: int = 0

    latency_ms: float = 0


class AgentResult(BaseModel):
    """统一业务执行结果。"""

    request_id: str

    status: Literal[
        "completed",
        "waiting_input",
        "denied",
        "not_found",
        "unsupported",
        "failed",
    ]

    answer: str

    metrics: ExecutionMetrics
