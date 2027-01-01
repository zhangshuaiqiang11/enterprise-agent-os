import asyncio
import json

from uuid import uuid4

from fastapi import HTTPException
from langsmith import traceable
from pydantic import ValidationError

from packages.adapters.base import InvokeRequest

from packages.services.agent_service import AgentService

from .contracts import (
    TaskRequest,
    TaskResult,
    TaskError,
)


class TaskScope:
    """
    每个父任务创建一次。

    调用者身份、允许委派的 Agent 范围、
    HTTP 客户端和注册中心均由服务端提供。
    """

    def __init__(
        self,
        *,
        request_id,
        allowed,
        user,
        client,
        registry,
    ):

        self.request_id = request_id

        self.parent_id = uuid4()

        self.allowed = frozenset(allowed)

        self.user = user

        self.client = client

        self.registry = registry

        # 当前父任务内的重复调用记录
        self.seen = {}

    # =================================================
    # 创建子任务
    # =================================================

    def task(
        self,
        target,
        **payload,
    ):

        return TaskRequest(
            request_id=self.request_id,
            parent_task_id=self.parent_id,
            target=target,
            payload=payload,
        )

    # =================================================
    # 统一任务委派入口
    # =================================================

    @traceable(
        name="delegate",
        process_inputs=lambda d: {
            "task_id": str(d["t"].task_id),
            "target": d["t"].target,
            "parent": str(d["t"].parent_task_id),
            "request": d["t"].request_id,
        },
        process_outputs=lambda r: {
            "status": r.status,
            "error": (r.error.code if r.error else None),
        },
    )
    async def call(
        self,
        t: TaskRequest,
    ):

        ids = {
            "task_id": t.task_id,
            "agent_id": t.target,
        }

        # 统一生成失败结果
        def fail(
            code,
            denied=False,
            retryable=False,
        ):

            return TaskResult(
                **ids,
                status=("denied" if denied else "failed"),
                error=TaskError(
                    code=code,
                    retryable=retryable,
                ),
            )

        # =============================================
        # 1. 检查任务归属与委派范围
        # =============================================

        if (
            t.request_id != self.request_id
            or t.parent_task_id != self.parent_id
            or t.target not in self.allowed
        ):

            return fail(
                "DELEGATION_DENIED",
                denied=True,
            )

        # =============================================
        # 2. 生成任务快照
        # =============================================

        snapshot = json.dumps(
            t.model_dump(mode="json"),
            sort_keys=True,
            allow_nan=False,
        )

        t = TaskRequest.model_validate_json(snapshot)

        # =============================================
        # 3. 重复任务检测
        # =============================================

        if t.task_id in self.seen:

            old, job = self.seen[t.task_id]

            if old != snapshot:

                return fail("TASK_ID_CONFLICT")

            return await job

        # =============================================
        # 4. 复用已有 AgentService
        # =============================================

        async def execute():

            try:

                result = await AgentService().invoke(
                    user=self.user,
                    client=self.client,
                    registry=self.registry,
                    agent_id=t.target,
                    request_id=t.request_id,
                    request=InvokeRequest(
                        input=t.payload,
                    ),
                )

                # 防止返回错误的 Agent 身份
                if result.agent_id != t.target:

                    return fail("WRONG_AGENT")

                return TaskResult(
                    **ids,
                    status=result.status,
                    error=TaskError(code="CHILD_INCOMPLETE", retryable=False) if result.status in {"failed","partial"} else None,
                    output=result.output,
                    thread_id=result.thread_id,
                )

            except HTTPException as exc:

                status_code = exc.status_code

                return fail(
                    f"HTTP_{status_code}",
                    denied=status_code
                    in (
                        401,
                        403,
                    ),
                    retryable=status_code
                    in (
                        429,
                        503,
                        504,
                    ),
                )

            except ValidationError:

                return fail("INVALID_RESULT")

        # =============================================
        # 5. 创建协程任务并登记
        # =============================================

        job = asyncio.create_task(execute())

        self.seen[t.task_id] = (
            snapshot,
            job,
        )

        return await job
