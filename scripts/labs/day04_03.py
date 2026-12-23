import asyncio
import os
import json

from types import SimpleNamespace
from typing import Literal
from unittest.mock import patch
from uuid import uuid4

import httpx

from langsmith import traceable
from pydantic import ValidationError

from packages.adapters.base import (
    AgentAdapter,
    InvokeResult,
)

from packages.adapters.registry import (
    BINDINGS,
    AdapterBinding,
)

from packages.orchestration.contracts import (
    Contract,
    TaskRequest,
)

from packages.orchestration.gateway import (
    TaskScope,
)

from packages.services.user_service import (
    Principal,
)

# =====================================================
# 1. 定义设备配置业务输入
# =====================================================


class DeviceInput(Contract):

    role: Literal[
        "frontend",
        "design",
    ]


# =====================================================
# 2. 本地设备配置能力
# =====================================================


class DeviceAdapter(AgentAdapter):

    async def invoke(
        self,
        *,
        client,
        user,
        request,
    ):

        role = DeviceInput.model_validate(request.input).role

        # 模拟不同岗位需要的设备配置
        ram = 32 if role == "design" else 16

        # 模拟当前库存只有16GB设备
        return InvokeResult(
            agent_id="device-advisor",
            status="completed",
            output={
                "ram_gb": ram,
                "available": ram == 16,
            },
        )


device = AdapterBinding(
    "device-advisor",
    "local",
    DeviceAdapter(),
    frozenset(
        {
            "agent:invoke",
            "asset:read",
        }
    ),
)


# =====================================================
# 3. 模拟租户 Agent 注册信息
# =====================================================


async def enabled(
    self,
    tenant_id,
    agent_id,
    **kwargs,
):

    return [
        SimpleNamespace(
            id=agent_id,
            protocol=b.protocol,
            binding=key,
            version="1.0",
            candidate_version=None,
            canary_percent=0,
        )
        for key, b in BINDINGS.items()
        if (tenant_id == "demo" and b.agent_id == agent_id)
    ]


# =====================================================
# 4. 记录下游HTTP调用次数
# =====================================================

hits = []


# =====================================================
# 5. 模拟远程HTTP和Aegra服务
# =====================================================


def mock_http(req):

    path = req.url.path

    hits.append(path)

    # 专利检索规划接口
    if path == "/v1/plan":

        topic = json.loads(req.content)["topic"]

        if topic == "模拟上游超时":

            raise httpx.ReadTimeout(
                "lab",
                request=req,
            )

        if topic == "模拟空白结果":

            return httpx.Response(
                200,
                json={
                    "plan": "",
                },
            )

        return httpx.Response(
            200,
            json={"plan": "先检索散热结构，再比较风道设计"},
        )

    # Aegra 创建线程
    if path == "/threads":

        return httpx.Response(
            200,
            json={"thread_id": "thread-demo"},
        )

    # Aegra 执行工作流
    if path == "/threads/thread-demo/runs/wait":

        return httpx.Response(
            200,
            json={},
        )

    # Aegra 检查工作流状态
    if path == "/threads/thread-demo/state":

        return httpx.Response(
            200,
            json={
                "next": [
                    "human_review",
                ],
                "values": {
                    "review_id": "review-demo",
                    "phase": "pending",
                },
            },
        )

    raise AssertionError(path)


# =====================================================
# 6. 主实验入口
# =====================================================


@traceable(name="day04-03")
async def main():

    user = Principal(
        user_id="u1",
        username="demo",
        tenant_id="demo",
        roles=(),
        permissions=(
            "agent:invoke",
            "asset:read",
            "review:read",
            "review:approve",
        ),
    )

    env = {
        "PATENT_AGENT_URL": "https://patent.invalid",
        "PATENT_AGENT_SERVICE_KEY": "test-only",
        "AGENT_SERVER_URL": "https://review.invalid",
    }

    # 仅在本次测试过程中替换外部依赖

    with (
        patch.dict(
            os.environ,
            env,
        ),
        patch.dict(
            BINDINGS,
            {"lab-device": device},
        ),
        patch(
            "packages.services.agent_service." "AgentRepository.list_enabled",
            enabled,
        ),
    ):

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(mock_http)
        ) as client:

            def scope(
                *targets,
                principal=user,
            ):

                return TaskScope(
                    request_id=str(uuid4()),
                    allowed=targets,
                    user=principal,
                    client=client,
                    registry=None,
                )

            # =========================================
            # 实验01：HR 调用设备配置能力
            # =========================================

            hr = scope("device-advisor")

            for role in (
                "frontend",
                "design",
            ):

                task = hr.task(
                    "device-advisor",
                    role=role,
                )

                out = await hr.call(task)

                assert out.status == "completed"

                action = "预约领用" if out.output["available"] else "转采购确认"

                print(
                    role,
                    out.output["ram_gb"],
                    action,
                )

            # =========================================
            # 实验02：禁止越权委派
            # =========================================

            blocked = await hr.call(
                hr.task(
                    "secure-review",
                    review_id="review-demo",
                )
            )

            assert blocked.status == "denied"

            assert not hits

            # =========================================
            # 实验03：知识产权任务并发去重
            # =========================================

            ip = scope(
                "patent-planner",
                "secure-review",
            )

            task = ip.task(
                "patent-planner",
                topic="低噪声服务器散热风道",
            )

            a, b = await asyncio.gather(
                ip.call(task),
                ip.call(task),
            )

            assert a == b

            assert a.status == "completed"

            assert hits == ["/v1/plan"]

            print(
                "检索方案",
                a.output["plan"],
            )

            # =========================================
            # 实验04：相同任务ID，不同业务参数
            # =========================================

            changed = TaskRequest(
                **{
                    **task.model_dump(),
                    "payload": {
                        "topic": "其他主题",
                    },
                }
            )

            conflict = await ip.call(changed)

            assert conflict.error.code == "TASK_ID_CONFLICT"

            # =========================================
            # 实验05：下游输入Schema校验
            # =========================================

            invalid = await ip.call(
                ip.task(
                    "patent-planner",
                    topic="短",
                )
            )

            assert invalid.error.code == "HTTP_422"

            # =========================================
            # 实验06：跨Agent发起审批
            # =========================================

            review = await ip.call(
                ip.task(
                    "secure-review",
                    review_id="review-demo",
                )
            )

            assert review.status == "waiting_input"

            assert review.thread_id == "thread-demo"

            print(
                "等待审批",
                review.thread_id,
            )

            # =========================================
            # 实验07：用户权限不足
            # =========================================

            weak = scope(
                "device-advisor",
                principal=user.model_copy(update={"permissions": ("agent:invoke",)}),
            )

            denied = await weak.call(
                weak.task(
                    "device-advisor",
                    role="design",
                )
            )

            assert denied.status == "denied"

            # =========================================
            # 实验08：拒绝伪造租户字段
            # =========================================

            try:

                TaskRequest(
                    **task.model_dump(),
                    tenant_id="other",
                )

            except ValidationError:

                pass

            else:

                raise AssertionError("身份字段越界")

            assert len(hits) == 4

            # =========================================
            # 实验09：租户没有启用目标Agent
            # =========================================

            other = scope(
                "device-advisor",
                principal=user.model_copy(update={"tenant_id": "other"}),
            )

            unavailable = await other.call(
                other.task(
                    "device-advisor",
                    role="design",
                )
            )

            assert unavailable.error.code == "HTTP_404"

            # =========================================
            # 实验10和11：超时与异常输出
            # =========================================

            for topic, code in [
                ("模拟上游超时", "HTTP_504"),
                ("模拟空白结果", "HTTP_502"),
            ]:

                result = await ip.call(
                    ip.task(
                        "patent-planner",
                        topic=topic,
                    )
                )

                assert result.error.code == code

                print(
                    topic,
                    code,
                )

            print(
                "PASS",
                hits,
            )


if __name__ == "__main__":

    asyncio.run(main())
