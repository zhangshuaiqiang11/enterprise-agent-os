import json

from graphlib import TopologicalSorter
from typing import Literal
from uuid import UUID
from time import perf_counter

from pydantic import Field

from .contracts import (
    Contract,
    TaskRequest,
    TaskResult,
)

# =====================================================
# 1. 当前业务允许使用的子代理
# =====================================================

Name = Literal[
    "hr",
    "device",
    "account",
    "kb",
]


# =====================================================
# 2. 计划异常
# =====================================================


class InvalidPlan(ValueError):
    pass


# =====================================================
# 3. 单个任务
# =====================================================


class Job(Contract):

    agent: Name

    needs: list[Name] = Field(
        max_length=3,
    )


# =====================================================
# 4. 完整执行计划
# =====================================================


class Plan(Contract):

    jobs: list[Job] = Field(
        min_length=1,
        max_length=4,
    )


# =====================================================
# 5. 子代理决策结果
# =====================================================


class Choice(Contract):

    key: str = Field(
        min_length=1,
        max_length=24,
    )


# =====================================================
# 6. 编译并校验任务依赖
# =====================================================


def compile_plan(plan):

    deps = {job.agent: job.needs for job in plan.jobs}

    # 检查重复任务、缺少HR
    if len(deps) != len(plan.jobs) or "hr" not in deps:
        raise InvalidPlan("duplicate_or_missing_hr")

    # 检查不存在的依赖、重复依赖
    for parents in deps.values():

        if len(set(parents)) != len(parents) or set(parents) - deps.keys():
            raise InvalidPlan("bad_dependency")

    # 检查循环依赖
    sorter = TopologicalSorter(deps)

    sorter.prepare()

    layers = []

    # 生成拓扑执行层级
    while sorter.is_active():

        ready = sorted(sorter.get_ready())

        layers.append(ready)

        sorter.done(*ready)

    # 业务依赖约束
    branches = sorted({"device", "account"} & deps.keys())

    for name, parents in deps.items():

        required = [] if name == "hr" else ["hr"]

        if name == "kb" and branches:
            required = branches

        if sorted(parents) != required:

            raise InvalidPlan("bad_policy")

    return deps, layers


# =====================================================
# 7. 各子代理独立的只读能力目录
# =====================================================

CAT = {
    "hr": {
        "office": "现场报到",
        "remote": "远程报到",
    },
    "device": {
        "normal": "标准机 16GB",
        "pro": "工作站 32GB",
    },
    "account": {
        "git": "申请 Git 只读",
        "design": "申请设计协作空间",
    },
    "kb": {
        "dev": "开发环境指南",
        "design": "设计系统指南",
        "remote": "远程接入指南",
    },
}


WORDS = {
    "device": "设备",
    "account": "账号",
    "kb": "知识库",
}

# =====================================================
# 8. 统一结构化模型调用
# =====================================================


async def ask(
    client,
    schema,
    instruction,
    data,
):

    result = await client.chat.completions.create(
        model="agent-fast",
        temperature=0,
        max_tokens=700,
        messages=[
            {
                "role": "system",
                "content": (
                    instruction
                    + " 只输出符合以下 Schema 的 JSON，"
                    + "不加代码围栏。"
                    + json.dumps(
                        schema.model_json_schema(),
                        ensure_ascii=False,
                    )
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    data,
                    ensure_ascii=False,
                ),
            },
        ],
    )

    content = result.choices[0].message.content or ""

    return schema.model_validate_json(content)


# =====================================================
# 9. 根据用户需求生成执行计划
# =====================================================


async def propose(
    client,
    text,
):

    # 真实模型规划
    if client:

        return await ask(
            client,
            Plan,
            (
                "为新人入职拆任务。"
                "hr 必选且 needs 为空。"
                "设备 device、账号 account、"
                "知识库 kb 按用户需求选，每项一次。"
                "device 和 account 只依赖 hr。"
                "kb 依赖所有已选的 device、account，"
                "两者都没选才只依赖 hr。"
            ),
            {
                "goal": text,
            },
        )

    # 离线可重复验收
    names = [name for name, word in WORDS.items() if word in text]

    branches = [name for name in names if name != "kb"]

    return Plan(
        jobs=[
            Job(
                agent="hr",
                needs=[],
            ),
        ]
        + [
            Job(
                agent=name,
                needs=(branches if name == "kb" and branches else ["hr"]),
            )
            for name in names
        ],
    )


# =====================================================
# 10. 创建独立子代理
# =====================================================


class Subagent:

    def __init__(
        self,
        task,
    ):

        self.task = task

        self.catalog = CAT[task.target]

    async def invoke(
        self,
        client,
    ):

        t = self.task

        # 真实大模型独立决策
        if client:

            pick = await ask(
                client,
                Choice,
                (
                    f"你是入职助手 {t.target}。"
                    "根据岗位、工作特点和上游结果，"
                    "从自己的只读目录选一个最合适的 key，"
                    "不执行申请。"
                ),
                {
                    "input": t.payload,
                    "catalog": self.catalog,
                },
            )

            key = pick.key

        # 离线确定性决策
        else:

            ux = t.payload["role"] == "设计"

            key = {
                "hr": "office",
                "device": ("pro" if ux else "normal"),
                "account": ("design" if ux else "git"),
                "kb": ("design" if ux else "dev"),
            }[t.target]

        # 禁止选择能力范围之外的结果
        if key not in self.catalog:

            raise InvalidPlan("invalid_choice")

        # 返回统一任务结果
        return TaskResult(
            task_id=t.task_id,
            agent_id=t.target,
            status="completed",
            output={
                "key": key,
                "value": self.catalog[key],
            },
        )


# =====================================================
# 11. 统一任务执行器
# =====================================================


async def execute(
    text,
    request_id,
    trace,
    emit,
    client=None,
):

    node = "planner"

    meta = {}

    started = perf_counter()

    try:

        # 1. 规划开始

        if not await emit(
            node,
            "plan.start",
            "running",
        ):
            return

        # 2. 提取本次课程支持的岗位

        roles = [
            role
            for role in (
                "前端",
                "设计",
            )
            if role in text
        ]

        if len(roles) != 1:

            raise InvalidPlan("role_required")

        facts = {
            "role": roles[0],
            "tags": [
                tag
                for tag in (
                    "远程",
                    "重度编译",
                    "出差",
                )
                if tag in text
            ],
        }

        # 3. 生成计划

        plan = await propose(
            client,
            text,
        )

        # 4. 校验并编译DAG

        deps, layers = compile_plan(plan)

        # 检查显式需求是否被遗漏
        if any(word in text and name not in deps for name, word in WORDS.items()):

            raise InvalidPlan("missing_job")

        dag = {
            "deps": deps,
            "layers": layers,
        }

        # 5. 记录完整任务计划

        if not await emit(
            node,
            "plan.ready",
            "completed",
            dag=dag,
            message=("计划已通过校验，执行 " + "、".join(deps)),
            ms=round((perf_counter() - started) * 1000),
        ):
            return

        # 6. 保存已经完成的任务结果

        results = {}

        # 7. 逐层调度

        for layer in layers:

            for node in layer:

                meta = {}

                started = perf_counter()

                # 只传递直接依赖的输出

                inputs = {parent: results[parent] for parent in deps[node]}

                # 创建独立任务契约

                task = TaskRequest(
                    request_id=request_id,
                    parent_task_id=UUID(trace),
                    target=node,
                    payload={
                        **facts,
                        "inputs": inputs,
                    },
                )

                meta = {
                    "task_id": str(task.task_id),
                    "parent_task_id": trace,
                    "inputs": task.payload,
                }

                # 子代理开始，允许运行时拒绝继续

                if not await emit(
                    node,
                    "agent.start",
                    "running",
                    **meta,
                ):
                    return

                # 创建并执行子代理

                result = await Subagent(task).invoke(client)

                results[node] = result.output["value"]

                # 记录子代理结果与耗时

                if not await emit(
                    node,
                    "agent.end",
                    "completed",
                    **meta,
                    output=result.output,
                    ms=round((perf_counter() - started) * 1000),
                ):
                    return

        # 8. 汇总最终结果

        await emit(
            "summary",
            "plan.end",
            "completed",
            status="completed",
            message=("入职建议（未执行写操作）\n" + "\n".join(results.values())),
        )

    except Exception as exc:

        reason = (
            str(exc)
            if isinstance(
                exc,
                InvalidPlan,
            )
            else type(exc).__name__
        )

        await emit(
            node,
            "plan.error",
            "failed",
            status="failed",
            **meta,
            message=(f"{node} 停止 · {reason}"),
        )
