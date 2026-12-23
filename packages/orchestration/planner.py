import json

from graphlib import TopologicalSorter
from typing import Literal
from uuid import UUID
from time import perf_counter

import asyncio

from openai import APIError

from pydantic import Field, ValidationError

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
    *,
    concurrency=2,
    scenario="normal",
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
            message=("计划通过 · " + " → ".join(" + ".join(row) for row in layers)),
            ms=round((perf_counter() - started) * 1000),
        ):
            return

    except Exception as exc:

        reason = str(exc) if isinstance(exc, InvalidPlan) else type(exc).__name__

        await emit(
            "planner",
            "plan.error",
            "failed",
            status="failed",
            message=f"规划中止 · {reason}",
        )

        return

    # =================================================
    # 6. 初始化并发执行环境
    # =================================================

    if concurrency not in (1, 2):

        raise ValueError("invalid_concurrency")

    clock = perf_counter()

    slots = asyncio.Semaphore(concurrency)

    outputs = {}

    errors = {}

    skipped = {}

    # 所有节点共用同一个计时起点

    def elapsed():

        return round((perf_counter() - clock) * 1000)

    # =================================================
    # 7. 单个子任务执行函数
    # =================================================

    async def branch(
        name,
        level,
    ):

        parents = deps[name]

        # 检查上游是否全部成功

        missing = [parent for parent in parents if parent not in outputs]

        # 上游失败，跳过当前节点

        if missing:

            ok = await emit(
                name,
                "agent.skip",
                "skipped",
                level=level,
                blocked_by=missing,
            )

            return ("skipped", missing) if ok else None

        # 创建独立任务

        task = TaskRequest(
            request_id=request_id,
            parent_task_id=UUID(trace),
            target=name,
            payload={
                **facts,
                "inputs": {parent: outputs[parent] for parent in parents},
            },
        )

        # 每个任务独立的观测信息

        meta = {
            "task_id": str(task.task_id),
            "parent_task_id": trace,
            "level": level,
            "inputs": task.payload,
        }

        # =============================================
        # 8. 限制同时执行的Agent数量
        # =============================================

        async with slots:

            # 真正获得执行名额后，才进入running

            if not await emit(
                name,
                "agent.start",
                "running",
                **meta,
            ):

                return None

            start = elapsed()

            try:

                # 单节点超时保护

                async with asyncio.timeout(20 if client else 3):

                    # =================================
                    # 离线模拟与故障演练
                    # =================================

                    if client is None:

                        await asyncio.sleep(
                            {
                                "hr": 0.6,
                                "account": 1.6,
                                "device": 2.4,
                                "kb": 0.6,
                            }[name]
                        )

                        # 模拟指定Agent失败

                        if scenario == name + "_fail":

                            raise InvalidPlan("demo_failure")

                        # 模拟设备Agent超时

                        if scenario == "device_timeout" and name == "device":

                            await asyncio.sleep(2)

                    # =================================
                    # 执行独立子代理
                    # =================================

                    result = await Subagent(task).invoke(client)

                    # 检查返回任务归属

                    if result.task_id != task.task_id or result.agent_id != name:

                        raise InvalidPlan("wrong_result")

                    # 当前只读子代理必须返回完整结果

                    if result.status != "completed":

                        raise InvalidPlan("unexpected_" + result.status)

                    value = result.output.get("value")

                    if not isinstance(value, str) or not value.strip():

                        raise InvalidPlan("invalid_output")

                    phase = "completed"

                    kind = "agent.end"

                    info = {
                        "output": result.output,
                    }

            # =========================================
            # 9. 独立分支异常处理
            # =========================================

            except (
                TimeoutError,
                APIError,
                InvalidPlan,
                ValidationError,
            ) as exc:

                phase = "failed"

                kind = "agent.error"

                value = str(exc) if isinstance(exc, InvalidPlan) else type(exc).__name__

                info = {
                    "error": value,
                }

            # =========================================
            # 10. 记录真实执行耗时
            # =========================================

            end = elapsed()

            ok = await emit(
                name,
                kind,
                phase,
                **meta,
                **info,
                start_ms=start,
                end_ms=end,
                ms=end - start,
            )

            # 如果用户已经取消，拒绝提交结果

            return (phase, value) if ok else None

    # =================================================
    # 11. 集中聚合数据
    # =================================================

    buckets = {
        "completed": outputs,
        "failed": errors,
        "skipped": skipped,
    }

    # =================================================
    # 12. DAG分层调度
    # =================================================

    for level, layer in enumerate(
        layers,
        1,
    ):

        # Fan-out

        async with asyncio.TaskGroup() as group:

            jobs = {
                name: group.create_task(
                    branch(
                        name,
                        level,
                    ),
                    name=name,
                )
                for name in layer
            }

        # 到达这里时，同层任务已经全部结束

        # Fan-in

        for name, job in jobs.items():

            item = job.result()

            # 运行任务已经被外部取消

            if item is None:

                return

            phase, value = item

            buckets[phase][name] = value

    # =================================================
    # 13. 计算整条任务最终状态
    # =================================================

    status = "completed"

    if errors or skipped:

        status = "partial" if set(outputs) - {"hr"} else "failed"

    # =================================================
    # 14. 汇总业务输出
    # =================================================

    lines = [f"{name} · {value}" for name, value in outputs.items()]

    lines += [f"{name} 失败 · {value}" for name, value in errors.items()]

    lines += [
        f"{name} 跳过 · 缺少 {', '.join(value)}" for name, value in skipped.items()
    ]

    total = elapsed()

    await emit(
        "summary",
        "plan.end",
        status,
        status=status,
        outputs=outputs,
        errors=errors,
        skipped=skipped,
        wall_ms=total,
        message=(f"只读建议 · {status} · 调度 {total} ms\n" + "\n".join(lines)),
    )
