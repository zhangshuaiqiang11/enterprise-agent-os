from typing import Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

# =====================================================
# 1. 公共契约基类
# =====================================================


class Contract(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
    )


# =====================================================
# 2. 子任务请求
# =====================================================


class TaskRequest(Contract):

    version: Literal["1.0"] = "1.0"

    request_id: str = Field(
        min_length=1,
        max_length=128,
    )

    parent_task_id: UUID

    task_id: UUID = Field(
        default_factory=uuid4,
    )

    target: str = Field(
        pattern=r"^[a-z][a-z0-9-]{0,63}$",
    )

    payload: dict[str, JsonValue]


# =====================================================
# 3. 统一任务错误
# =====================================================


class TaskError(Contract):

    code: str

    retryable: bool = False


# =====================================================
# 4. 统一任务结果
# =====================================================


class TaskResult(Contract):

    task_id: UUID

    agent_id: str

    status: Literal[
        "completed",
        "waiting_input",
        "partial",
        "denied",
        "failed",
    ]

    output: dict[str, JsonValue] = Field(
        default_factory=dict,
    )

    thread_id: str | None = None

    error: TaskError | None = None

    @model_validator(mode="after")
    def check_status(self):

        requires_error = self.status in {
            "failed",
            "denied",
            "partial",
        }

        if requires_error != (self.error is not None):

            raise ValueError("状态与错误信息不匹配")

        if self.status == "waiting_input" and not self.thread_id:

            raise ValueError("缺少恢复线程")

        return self
