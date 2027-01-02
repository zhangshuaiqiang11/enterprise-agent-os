import json
import re

from graphlib import CycleError, TopologicalSorter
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

    try:
        sorter.prepare()
    except CycleError as exc:
        raise InvalidPlan("cyclic_dependency") from exc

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

from .onboarding import JOBS
from packages.governance.model_limits import request_output_limit, reasoning_options

ROLES = tuple(sorted(JOBS, key=len, reverse=True))


def find_roles(raw):
    if not ROLES:
        return []
    return re.findall("|".join(map(re.escape, ROLES)), raw.upper())


# 按岗位生成只读建议。不得依据输入的职级直接分配权限。
for job, (department, system) in JOBS.items():
    CAT["account"][job] = f"申请{system}基础账号，范围待核验"
    CAT["kb"][job] = f"{department} · {job}入职指南"


def allowed_catalog(name, role):
    if name == "account":
        key = (
            "design"
            if role == "设计"
            else ("git" if role in {"前端", "后端", "测试", "算法"} else role)
        )
        return {key: CAT[name][key]}
    if name == "kb":
        key = (
            "design"
            if role == "设计"
            else ("dev" if role in {"前端", "后端", "测试", "算法"} else role)
        )
        return {k: CAT[name][k] for k in (key, "remote")}
    return CAT[name]


# =====================================================
# 每个Agent允许读取的标签、上游结果
# =====================================================

RULES = {
    "hr": (
        {"远程"},
        set(),
    ),
    "device": (
        {
            "重度编译",
            "出差",
        },
        {"hr"},
    ),
    "account": (
        set(),
        set(),
    ),
    "kb": (
        {"远程"},
        {
            "device",
            "account",
        },
    ),
}

# =====================================================
# 从用户原始请求提取允许使用的业务事实
# =====================================================


def safe_goal(raw: str) -> str:

    # 1. 统一英文大小写，去除空白字符
    text = re.sub(
        r"\s+",
        "",
        raw.upper(),
    )

    # 2. 提取当前业务支持的岗位
    roles = re.findall(
        "|".join(ROLES),
        text,
    )

    if len(roles) != 1:
        raise InvalidPlan("请明确一个入职岗位")

    # 3. 提取允许传递的业务标签
    tags = [
        tag
        for tag in (
            "远程",
            "重度编译",
            "出差",
        )
        if tag in text
    ]

    # 4. 移除已经提取的岗位和标签
    for word in [roles[0], *tags]:
        text = text.replace(word, "")

    # 5. 分别保存需要办理和明确排除的任务
    include = set()
    exclude = set()

    # 用户明确表示“只需要”的范围
    only = None

    # 6. 将输入拆成不同业务短句
    for part in re.split(
        r"[，,；;。]",
        text,
    ):

        # 移除已知的业务描述
        part = re.sub(
            r"^(?:我是|请帮我|帮我|请)?"
            r"(?:岗位|岗|工程师|师)?"
            r"(?:新人|新员工)?"
            r"(?:入职)?",
            "",
            part,
        ).removesuffix("建议")

        if not part:
            continue

        # 7. 完整匹配业务动作与任务对象
        match = re.fullmatch(
            r"(不需要|不要|不用|无需|只需要|只要|仅需|需要|给出|申请|安排|办理)?"
            r"(?:开通|开|申请|办理)?"
            r"((?:设备|账号|知识库)"
            r"(?:[、和及与]?(?:设备|账号|知识库))*)",
            part,
        )

        # 无法识别的条件禁止静默丢弃
        if not match:
            raise InvalidPlan("范围不明确，请分开写要办与不办的项目")

        op, names = match.groups()

        # 提取当前短句涉及的任务
        items = {word for word in WORDS.values() if word in names}

        # 8. 区分正向请求和排除请求
        if op in {
            "不需要",
            "不要",
            "不用",
            "无需",
        }:
            exclude.update(items)

        else:

            if op in {
                "只需要",
                "只要",
                "仅需",
            }:

                if only is not None:
                    raise InvalidPlan("请把仅需的项目写在同一组")

                only = items

            include.update(items)

    # 9. 检查办理范围冲突
    if include & exclude or (only is not None and only != include):
        raise InvalidPlan("办理范围有冲突，请重新确认")

    # 10. 防止没有明确业务目标就开始执行
    if not include and (exclude or "入职" not in text):
        raise InvalidPlan("请明确要办理的项目")

    # 11. 按固定顺序生成可信的规划目标
    tasks = [word for word in WORDS.values() if word in include]

    return " ".join(
        [
            "入职",
            roles[0],
            *tags,
            *tasks,
        ]
    )


# =====================================================
# 上下文投影
# =====================================================


def project(
    name,
    facts,
    parents,
    outputs,
    pref,
    source,
    budget,
):

    # 读取服务端策略

    tags, upstream = RULES[name]

    role = facts["role"]

    if role not in ROLES:

        raise InvalidPlan("invalid_role")

    # 默认只允许基础岗位信息

    data = {
        "role": role,
        "inputs": {},
    }

    fields = ["role"]
    if name in {"hr", "account"}:
        data["grade"] = facts.get("grade", "未注明")
        fields.append("grade")

    filtered = ["raw_text"]

    # =============================================
    # 1. 筛选当前Agent允许读取的标签
    # =============================================

    if tags:

        data["tags"] = sorted(tags.intersection(facts["tags"]))

    for tag in (
        "远程",
        "重度编译",
        "出差",
    ):

        if tag in facts["tags"]:

            target = fields if tag in tags else filtered

            target.append("tags." + tag)

    # =============================================
    # 2. 筛选允许读取的上游结果
    # =============================================

    for parent in parents:

        if parent in upstream:

            # 上游结果必须来自受控目录

            if outputs[parent] not in CAT[parent].values():

                raise InvalidPlan("unsafe_parent_output")

            data["inputs"][parent] = outputs[parent]

            fields.append("inputs." + parent)

        else:

            filtered.append("inputs." + parent)

    # =============================================
    # 3. 注入当前Agent自己的偏好
    # =============================================

    if pref in allowed_catalog(name, role):

        data["preference"] = pref

        fields.append("preference")

    # =============================================
    # 4. 创建脱敏的上下文审计信息
    # =============================================

    audit = {
        "fields": fields,
        "filtered": filtered,
        "options": list(allowed_catalog(name, role)),
        "memory": source,
        "tokens": {
            "limit": budget * 15 // 100,
            "mode": "pending",
        },
    }

    return data, audit


# =====================================================
# 统一模型调用与Token预算治理
# =====================================================


async def ask(
    client,
    schema,
    instruction,
    data,
    audit,
):

    messages = [
        {
            "role": "system",
            "content": (
                instruction
                + " 只输出符合此 Schema 的 JSON。"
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
    ]

    tokens = audit["tokens"]

    # =============================================
    # 1. 请求前估算
    # =============================================

    estimate = (
        len(
            json.dumps(
                messages,
                ensure_ascii=False,
            ).encode()
        )
        + 64
    )

    # =============================================
    # 2. 计算当前允许的最大输出额度
    # =============================================

    cap = request_output_limit(max(0, tokens["limit"] - estimate), estimate)

    tokens.update(
        estimate=estimate,
        cap=cap,
    )

    # =============================================
    # 3. 预算不足则拒绝调用
    # =============================================

    minimum = 256 if schema is Plan else 32

    if cap < minimum:

        tokens.update(
            mode="blocked",
            cap=0,
        )

        raise InvalidPlan("budget_exceeded")

    # =============================================
    # 4. 离线模式不产生真实调用
    # =============================================

    if client is None:

        tokens.update(
            mode="offline",
        )

        return None

    # =============================================
    # 5. 真实模型调用
    # =============================================

    tokens.update(
        mode="unknown",
    )

    result = await client.chat.completions.create(
        model="agent-fast",
        temperature=0,
        max_tokens=cap,
        messages=messages,
        **reasoning_options(structured=True),
    )

    # =============================================
    # 6. 获取网关实报Token
    # =============================================

    usage = result.usage

    if (
        usage
        and isinstance(
            usage.prompt_tokens,
            int,
        )
        and isinstance(
            usage.completion_tokens,
            int,
        )
    ):

        tokens.update(
            mode="actual",
            input=usage.prompt_tokens,
            output=usage.completion_tokens,
        )

        total = usage.prompt_tokens + usage.completion_tokens

        if total > tokens["limit"]:

            raise InvalidPlan("usage_over_limit")

    # =============================================
    # 7. 校验结构化结果
    # =============================================

    choice = result.choices[0]
    if choice.finish_reason == "length":
        raise InvalidPlan("model_output_truncated")
    return schema.model_validate_json(choice.message.content or "")


# =====================================================
# 9. 根据用户需求生成执行计划
# =====================================================


async def propose(
    client,
    text,
    audit,
):

    answer = await ask(
        client,
        Plan,
        (
            "入职。hr 必选，无依赖。"
            "设备 device 和账号 account 按需选择，"
            "仅依赖 hr。"
            "若请求知识库，kb 依赖全部已选 "
            "device、account，"
            "两者都没有才依赖 hr。"
        ),
        {
            "goal": text,
        },
        audit,
    )

    if answer is not None:

        return answer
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

        self.catalog = allowed_catalog(task.target, task.payload["role"])

    async def invoke(
        self,
        client,
        audit,
    ):

        t = self.task

        # 真实模型与离线模式都进行预算治理

        pick = await ask(
            client,
            Choice,
            (
                f"你负责 {t.target}。"
                "根据岗位和上游信息从目录选择 key，"
                "优先考虑 preference。"
            ),
            {
                "input": t.payload,
                "catalog": self.catalog,
            },
            audit,
        )

        # 真实大模型决策

        if pick is not None:

            key = pick.key

        # 离线演练优先使用已有偏好

        else:

            ux = t.payload["role"] == "设计"
            fallback = next(iter(self.catalog))
            if t.target == "device":
                fallback = "pro" if ux else "normal"
            key = t.payload.get("preference") or fallback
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
    token_budget=10000,
    recall=None,
    grade="未注明",
):

    node = "planner"

    # 第一层输入治理

    text = safe_goal(text)

    # Planner 自己的上下文审计

    plan_audit = {
        "fields": [
            "goal",
        ],
        "filtered": [
            "raw_text",
        ],
        "options": list(CAT),
        "memory": "none",
        "tokens": {
            "limit": token_budget * 40 // 100,
            "mode": "pending",
        },
    }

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

        roles = find_roles(text)

        if len(roles) != 1:

            raise InvalidPlan("role_required")

        facts = {
            "role": roles[0],
            "grade": grade,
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
            plan_audit,
        )

        # 4. 校验并编译DAG

        deps, layers = compile_plan(plan)

        expected = {"hr"} | {name for name, word in WORDS.items() if word in text}

        if set(deps) != expected:

            raise InvalidPlan("scope_mismatch")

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
            audit=plan_audit,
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
            audit=plan_audit,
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

        # =============================================
        # 1. 读取当前子代理专属记忆
        # =============================================

        pref, source = (
            await recall(
                name,
                facts["role"],
            )
            if recall
            else (None, "miss")
        )

        # =============================================
        # 2. 执行上下文投影
        # =============================================

        data, audit = project(
            name,
            facts,
            parents,
            outputs,
            pref,
            source,
            token_budget,
        )

        # =============================================
        # 3. 使用投影后的数据创建任务
        # =============================================

        task = TaskRequest(
            request_id=request_id,
            parent_task_id=UUID(trace),
            target=name,
            payload=data,
        )

        # 每个任务独立的观测信息

        meta = {
            "task_id": str(task.task_id),
            "parent_task_id": trace,
            "level": level,
            "audit": audit,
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

                    result = await Subagent(task).invoke(
                        client,
                        audit,
                    )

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

        # 扇出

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

        # 扇入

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

    if not await emit("summary", "summary.start", "running"):
        return
    summary_started = perf_counter()
    lines = [f"{name} · {value}" for name, value in outputs.items()]

    lines += [f"{name} 失败 · {value}" for name, value in errors.items()]

    lines += [
        f"{name} 跳过 · 缺少 {', '.join(value)}" for name, value in skipped.items()
    ]

    total = elapsed()
    message = f"只读建议 · {status} · 调度 {total} ms\n" + "\n".join(lines)
    summary_ms = round((perf_counter() - summary_started) * 1000, 1)

    await emit(
        "summary",
        "plan.end",
        status,
        status=status,
        outputs=outputs,
        errors=errors,
        skipped=skipped,
        wall_ms=total,
        summary_ms=summary_ms,
        message=message,
    )
