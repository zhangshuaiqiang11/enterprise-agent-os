import asyncio
import os
import secrets

from typing import Literal
from typing_extensions import TypedDict

from uuid import UUID, uuid4, uuid5

import httpx

from fastapi import (
    FastAPI,
    Header,
    HTTPException,
)

from pydantic import (
    TypeAdapter,
    ValidationError,
)

from langgraph.graph import (
    START,
    END,
    StateGraph,
)

from langgraph.types import (
    Command,
    interrupt,
)

from packages.orchestration.contracts import (
    Contract,
    TaskRequest,
    TaskResult,
)

# =====================================================
# 01. 实验配置
# =====================================================

from contextvars import ContextVar
from fastapi import Response

# 从环境变量读取内部服务密钥
KEY = os.getenv("DAY0407_KEY", "")


# 当前请求独立的 RPC 观测记录
calls07 = ContextVar(
    "calls07",
    default=None,
)


async def send07(client, task, key):

    log = calls07.get()

    # 只记录观测需要的信息
    # 不记录密钥、请求头和完整业务内容
    item = {
        "op": task.payload["op"],
        "task": str(task.task_id),
        "http": "无响应",
    }

    if log is not None:
        log.append(item)

    response = await client.post(
        URL,
        headers={
            "X-Lab-Key": key,
        },
        json=task.model_dump(mode="json"),
    )

    item.update(
        http=response.status_code,
        replay=response.headers.get("X-Replay") == "1",
    )

    return response


URL = "http://127.0.0.1:18107/v1/tasks"

api = FastAPI(
    title="Day04-07 Remote Agent Service",
)


@api.get("/health")
async def health():
    # 只证明进程在听端口，不代表交接业务已经完成。
    return {"status": "ok", "service": "day04-07"}

# 已经执行过的任务
# 键: task_id
# 值: (原始请求, 执行结果)
seen = {}

# 正在等待用户回复的IT工单
# 键: parent_task_id
# 值: ticket
pending = {}


# =====================================================
# 02. 跨Agent业务契约
# =====================================================


class Check(Contract):

    op: Literal["check"]

    role: Literal[
        "frontend",
        "design",
    ]


class OpenIT(Contract):

    op: Literal["open"]

    ram: Literal[32]


class Reply(Contract):

    op: Literal["reply"]

    ticket: str

    choice: Literal[
        "loan",
        "wait",
    ]


body = TypeAdapter(Check | OpenIT | Reply)


# =====================================================
# 03. 远程Agent任务接收入口
# =====================================================


@api.post("/v1/tasks")
async def handle(
    t: TaskRequest,
    response: Response,
    x_lab_key: str = Header(default=""),
) -> TaskResult:

    # 服务身份校验
    if not KEY or not secrets.compare_digest(
        KEY.encode(),
        x_lab_key.encode(),
    ):

        raise HTTPException(
            403,
            "forbidden",
        )

    k = t.task_id

    # =============================================
    # 幂等检查
    # =============================================

    if k in seen:

        old, result = seen[k]

        # 相同任务ID不能偷偷修改业务参数
        if old != t:

            raise HTTPException(
                409,
                "TASK_ID_CONFLICT",
            )
        # 明确告知调用方本次命中了幂等记录
        response.headers["X-Replay"] = "1"

        print(
            "REPLAY",
            k,
            flush=True,
        )

        return result

    ids = {
        "task_id": k,
        "agent_id": t.target,
    }

    p = t.parent_task_id

    # =============================================
    # 业务参数校验
    # =============================================

    try:

        data = body.validate_python(
            t.payload,
            strict=True,
        )

    except ValidationError:

        raise HTTPException(
            422,
            "bad payload",
        )

    # =============================================
    # Agent A: 设备查询
    # =============================================

    if t.target == "device-advisor" and isinstance(data, Check):

        ram = 16 if data.role == "frontend" else 32

        result = TaskResult(
            **ids,
            status="completed",
            output={
                "ram": ram,
                "available": ram == 16,
            },
        )

    # =============================================
    # Agent B: IT接受移交
    # =============================================

    elif t.target == "it-support" and isinstance(data, OpenIT):

        if p in pending:

            raise HTTPException(
                409,
                "already open",
            )

        ticket = str(uuid4())

        pending[p] = ticket

        result = TaskResult(
            **ids,
            status="waiting_input",
            thread_id=ticket,
            output={"question": ("32G 缺货。" "先借 16G，还是等 32G？")},
        )

    # =============================================
    # Agent B: IT处理用户回复
    # =============================================

    elif t.target == "it-support" and isinstance(data, Reply):

        if pending.get(p) != data.ticket:

            raise HTTPException(
                409,
                "stale ticket",
            )

        plan = "先借 16G" if data.choice == "loan" else "等待 32G"

        result = TaskResult(
            **ids,
            status="completed",
            thread_id=data.ticket,
            output={
                "plan": plan,
            },
        )

        # 当前工单已经完成
        del pending[p]

    else:

        raise HTTPException(
            422,
            "unknown task",
        )

    # =============================================
    # 保存业务执行结果
    # =============================================

    seen[k] = (
        t,
        result,
    )

    print(
        "EXEC",
        data.op,
        k,
        flush=True,
    )

    # =============================================
    # 故障注入
    # 模拟业务已经执行成功
    # 但调用方收到503错误
    # =============================================

    if data.op == "reply" and os.getenv("FAIL_ONCE") == "1":

        raise HTTPException(
            503,
            "after commit",
        )

    return result


# =====================================================
# 04. 主Graph输入和内部状态
# =====================================================


class Input(TypedDict):

    role: Literal[
        "frontend",
        "design",
    ]


class State(Input, total=False):

    # 当前业务实例ID
    case: str

    # 当前业务负责人
    owner: str

    # IT远程工单
    ticket: str

    # IT提出的问题
    question: str

    # 用户的选择
    choice: str

    # 设备配置
    ram: int

    # 设备处理方案
    plan: str

    # 最终答案
    answer: str


# =====================================================
# 05. 跨服务通信客户端
# =====================================================


async def rpc(
    s,
    target,
    op,
    **fields,
):

    parent = UUID(s["case"])

    # 使用稳定的子任务ID
    # 同一业务步骤重试时，task_id保持不变
    t = TaskRequest(
        request_id=s["case"],
        parent_task_id=parent,
        task_id=uuid5(
            parent,
            f"{target}/{op}",
        ),
        target=target,
        payload={
            "op": op,
            **fields,
        },
    )

    async with httpx.AsyncClient(
        timeout=3,
        trust_env=False,
    ) as client:

        # 最多执行两次
        for attempt in range(2):

            try:

                r = await send07(
                    client,
                    t,
                    KEY,
                )

                r.raise_for_status()

                break

            except httpx.HTTPStatusError as exc:

                # 本实验只对503进行HTTP重试
                if attempt or exc.response.status_code != 503:

                    raise

            except httpx.TimeoutException:

                if attempt:

                    raise

            await asyncio.sleep(0.2)

    # 远程结果契约校验
    out = TaskResult.model_validate_json(r.content)

    # 校验结果归属
    if out.task_id != t.task_id or out.agent_id != target:

        raise ValueError("WRONG_RESULT")

    # 每一种业务操作都有自己的预期状态
    expected = "waiting_input" if op == "open" else "completed"

    if out.status != expected:

        raise ValueError(f"{op}: {out.status} {out.error}")

    return out


# =====================================================
# 06. HR开始业务
# =====================================================


def start(s):

    return {
        "case": str(uuid4()),
        "ram": 0,
        "owner": "hr",
        "ticket": "",
        "question": "",
        "choice": "",
        "plan": "",
        "answer": "",
    }


# =====================================================
# 07. Delegation: HR委派设备查询
# =====================================================


async def delegate(
    s,
) -> Command[
    Literal[
        "handoff",
        "finish",
    ]
]:

    out = await rpc(
        s,
        "device-advisor",
        "check",
        role=s["role"],
    )

    # 前端岗位有库存
    if s["role"] == "frontend" and out.output == {
        "ram": 16,
        "available": True,
    }:

        return Command(
            update={
                "plan": "直接领 16G",
                "ram": 16,
            },
            goto="finish",
        )

    # 检查远程数据是否符合本课业务契约
    if s["role"] != "design" or out.output != {
        "ram": 32,
        "available": False,
    }:

        raise ValueError("BAD_STOCK")

    # 设计岗位缺货，进入移交
    return Command(
        update={
            "ram": 32,
        },
        goto="handoff",
    )


# =====================================================
# 08. Handoff: HR将业务移交给IT
# =====================================================


async def handoff(s):

    out = await rpc(
        s,
        "it-support",
        "open",
        ram=s["ram"],
    )

    question = out.output.get("question")

    if not isinstance(question, str) or not question.strip():

        raise ValueError("BAD_QUESTION")

    # 只有IT接受移交后
    # 才更新当前负责人
    return {
        "owner": "it",
        "ticket": out.thread_id,
        "question": question,
    }


# =====================================================
# 09. Interrupt: IT等待用户回复
# =====================================================


def ask(s):

    while True:

        a = interrupt(
            {
                "from": s["owner"],
                "question": s["question"],
                "options": [
                    "loan",
                    "wait",
                ],
            }
        )

        # 支持字符串和JSON对象两种恢复输入
        if isinstance(a, dict):

            a = a.get("choice")

        if a in (
            "loan",
            "wait",
        ):

            return {
                "choice": a,
            }


# =====================================================
# 10. Resume: 将员工的选择提交给IT
# =====================================================


async def resolve(s):

    if s["owner"] != "it":

        raise ValueError("WRONG_OWNER")

    out = await rpc(
        s,
        "it-support",
        "reply",
        ticket=s["ticket"],
        choice=s["choice"],
    )

    # 防止远程返回其他工单结果
    if out.thread_id != s["ticket"]:

        raise ValueError("WRONG_TICKET")

    expected_plan = {
        "loan": "先借 16G",
        "wait": "等待 32G",
    }[s["choice"]]

    if out.output.get("plan") != expected_plan:

        raise ValueError("BAD_PLAN")

    # IT完成业务，控制权还给HR
    return {
        "owner": "hr",
        "plan": out.output["plan"],
        "ticket": "",
        "question": "",
    }


# =====================================================
# 11. HR汇总结果
# =====================================================


def finish(s):

    if s["owner"] != "hr":

        raise ValueError("WRONG_OWNER")

    return {
        "answer": ("HR 已记录设备方案：" + s["plan"]),
    }


# =====================================================
# 12. Graph编排
# =====================================================

builder = StateGraph(
    State,
    input_schema=Input,
)

for fn in (
    start,
    delegate,
    handoff,
    ask,
    resolve,
    finish,
):

    builder.add_node(fn)

builder.add_edge(
    START,
    "start",
)

builder.add_edge(
    "start",
    "delegate",
)

# delegate使用Command动态路由
# 此处无需继续添加delegate的静态边

builder.add_edge(
    "handoff",
    "ask",
)

builder.add_edge(
    "ask",
    "resolve",
)

builder.add_edge(
    "resolve",
    "finish",
)

builder.add_edge(
    "finish",
    END,
)

# 提供给Agent Server加载
graph = builder.compile()


# =====================================================
# 13. 自动化验收
# =====================================================


async def test():

    from langgraph.checkpoint.memory import (
        InMemorySaver,
    )

    g = builder.compile(checkpointer=InMemorySaver())

    # =============================================
    # 实验1、2、3
    # 正常库存、临时设备、等待设备
    # =============================================

    for role, choice, plan in [
        (
            "frontend",
            None,
            "直接领 16G",
        ),
        (
            "design",
            "loan",
            "先借 16G",
        ),
        (
            "design",
            "wait",
            "等待 32G",
        ),
    ]:

        cfg = {
            "configurable": {
                "thread_id": str(uuid4()),
            }
        }

        r = await g.ainvoke(
            {
                "role": role,
            },
            cfg,
        )

        if choice:

            assert r["__interrupt__"]

            assert r["owner"] == "it"

            ticket = r["ticket"]

            # =====================================
            # 实验4: 输入无效选项
            # =====================================

            r = await g.ainvoke(
                Command(
                    resume={
                        "choice": "bad",
                    }
                ),
                cfg,
            )

            assert r["__interrupt__"]

            assert r["ticket"] == ticket

            # =====================================
            # 实验5: 恢复并提交正确选项
            # =====================================

            r = await g.ainvoke(
                Command(
                    resume={
                        "choice": choice,
                    }
                ),
                cfg,
            )

        assert r["owner"] == "hr"

        assert not r["ticket"]

        assert r["plan"] == plan

        print(
            "PASS",
            role,
            choice,
            r["answer"],
        )

    # =============================================
    # 实验6: 服务身份与任务幂等
    # =============================================

    t = TaskRequest(
        request_id="lab",
        parent_task_id=uuid4(),
        target="device-advisor",
        payload={
            "op": "check",
            "role": "frontend",
        },
    )

    async with httpx.AsyncClient(
        trust_env=False,
    ) as c:

        async def post(task, key):

            return await send07(
                c,
                task,
                key,
            )

        # 错误服务密钥
        assert (await post(t, "")).status_code == 403

        # 并发提交相同任务
        a, b = await asyncio.gather(
            post(t, KEY),
            post(t, KEY),
        )

        assert a.status_code == b.status_code == 200

        assert a.json() == b.json()
        assert sum(r.headers.get("X-Replay") == "1" for r in (a, b)) == 1

        # =========================================
        # 实验7: 同一任务ID修改业务参数
        # =========================================

        changed = t.model_copy(
            update={
                "payload": {
                    "op": "check",
                    "role": "design",
                },
            }
        )

        assert (await post(changed, KEY)).status_code == 409

        # =========================================
        # 实验8: 使用失效工单
        # =========================================

        stale = t.model_copy(
            update={
                "task_id": uuid4(),
                "target": "it-support",
                "payload": {
                    "op": "reply",
                    "ticket": "old",
                    "choice": "loan",
                },
            }
        )

        assert (await post(stale, KEY)).status_code == 409

        # =========================================
        # 实验9: 非法扩展业务参数
        # =========================================

        bad = t.model_copy(
            update={
                "task_id": uuid4(),
                "payload": {
                    **t.payload,
                    "tenant_id": "other",
                },
            }
        )

        assert (await post(bad, KEY)).status_code == 422

        print("PASS 403 / replay / conflict / stale / 422")


if __name__ == "__main__":

    asyncio.run(test())
