import asyncio
import json
import logging

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
)

from fastapi.responses import StreamingResponse

from pydantic import BaseModel, ConfigDict, Field

from sqlalchemy import select

from sqlalchemy.orm.attributes import flag_modified

from packages.database.models import StudioRun as Run

from packages.database.session import SessionLocal

from packages.security.auth import (
    get_current_user,
    bearer,
)

import os

from openai import AsyncOpenAI

from datetime import timedelta

from sqlalchemy import delete

from sqlalchemy.dialects.postgresql import (
    insert,
)

from packages.database.models import (
    AgentPreference as Pref,
)

from packages.orchestration.planner import (
    execute,
    CAT,
    Name,
    WORDS,
    safe_goal,
)

router = APIRouter(
    prefix="/api/v1/studio",
    tags=["Studio"],
)


# =====================================================
# 1. 基础配置
# =====================================================

steps = [
    "岗位确认",
    "设备选型 Skill",
    "库存工具",
    "采购审批",
    "生成建议",
]

terminal = {
    "completed",
    "partial",
    "rejected",
    "denied",
    "failed",
    "cancelled",
}

# 教学演练的节点推进间隔
delay = 1.5


# =====================================================
# 2. 身份认证
# =====================================================


async def viewer(
    request: Request,
    credentials=Depends(bearer),
):

    async with SessionLocal() as db:

        user = await get_current_user(
            request,
            credentials,
            db,
        )

    if "agent:invoke" not in user.permissions:

        raise HTTPException(
            status_code=403,
            detail="无权访问观测中心",
        )

    return user


# =====================================================
# 3. 统一数据访问范围
# =====================================================


def scope(user):

    return select(Run).where(
        Run.tenant == user.tenant_id,
        Run.owner == user.user_id,
    )


# =====================================================
# 4. 记录执行事件与状态快照
# =====================================================


def event(
    r,
    node,
    kind,
    status,
    actor="runtime",
    **changes,
):

    r.updated = datetime.now(timezone.utc)

    d = r.doc

    d["state"].update(changes)

    d["status"] = status

    d["rev"] += 1

    events = d["events"]

    begin = events[-1]["at"] if events else r.updated.isoformat()

    events.append(
        {
            "seq": d["rev"],
            "at": r.updated.isoformat(),
            "begin": begin,
            "node": node,
            "span": f"{r.id}:{d['rev']}",
            "parent": r.id,
            "kind": kind,
            "actor": actor,
            "status": status,
            "snapshot": d["state"].copy(),
        }
    )

    # 告诉SQLAlchemy嵌套JSON已发生变化
    flag_modified(
        r,
        "doc",
    )


# =====================================================
# 5. 创建Trace
# =====================================================


async def create(
    user,
    request,
    name,
    mode,
    **initial,
):

    key = uuid4().hex

    r = Run(
        id=key,
        tenant=user.tenant_id,
        owner=user.user_id,
        doc={
            "id": key,
            "name": name,
            "mode": mode,
            "rev": 0,
            "state": {},
            "request": request.state.request_id,
            "events": [],
        },
    )

    event(
        r,
        "入口",
        "start",
        "running",
        user.user_id,
        pos=0,
        **initial,
    )

    async with SessionLocal.begin() as db:

        db.add(r)

    return key


# =====================================================
# 6. 读取Trace
# =====================================================


async def read(
    key,
    user,
):

    async with SessionLocal() as db:

        r = await db.scalar(scope(user).where(Run.id == key))

        if not r:

            raise HTTPException(
                status_code=404,
                detail="运行记录不存在",
            )

        return r.doc


# =====================================================
# 7. 查询最近30条Trace
# =====================================================


@router.get("")
async def recent(
    user=Depends(viewer),
):

    async with SessionLocal() as db:

        rows = await db.scalars(scope(user).order_by(Run.updated.desc()).limit(30))

        return [
            {
                key: r.doc[key]
                for key in (
                    "id",
                    "name",
                    "status",
                )
            }
            for r in rows
        ]


# =====================================================
# 8. 查询单个Trace详情
# =====================================================


@router.get("/{key}")
async def detail(
    key: str,
    user=Depends(viewer),
):

    return await read(
        key,
        user,
    )


# =====================================================
# 9. SSE实时事件流
# =====================================================


@router.get("/{key}/stream")
async def stream(
    key: str,
    after: int = 0,
    user=Depends(viewer),
):

    await read(key, user)

    async def frames(rev):

        # 每次连接保持约20秒
        # 前端在非终态下自动重新订阅

        for _ in range(40):

            d = await read(
                key,
                user,
            )

            if d["rev"] > rev:

                rev = d["rev"]

                yield (f"id: {rev}\n" f"data: {json.dumps(d)}\n\n")

            if d["status"] in terminal:

                return

            await asyncio.sleep(0.5)

    return StreamingResponse(
        frames(after),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


# =====================================================
# 10. 设备申请教学工作流
# =====================================================


def advance(r):

    d = r.doc

    state = d["state"]

    i = state["pos"]

    node = steps[i]

    # 节点0：等待用户补充岗位

    if i == 0:

        event(
            r,
            node,
            "interrupt",
            "waiting_input",
            interrupt={
                "node": node,
                "message": "请选择你的岗位。可选前端、设计、HR、HRBP，也可以直接输入其他岗位。",
                "options": [
                    {
                        "label": "前端 · 16GB",
                        "value": "frontend",
                    },
                    {
                        "label": "设计 · 32GB",
                        "value": "design",
                    },
                    {
                        "label": "HR",
                        "value": "HR",
                    },
                    {
                        "label": "HRBP",
                        "value": "HRBP",
                    },
                ],
            },
        )

    # 节点1：模拟设备选型Skill

    elif i == 1:

        role = str(state.get("role") or "")

        ram = 32 if (role == "design" or "设计" in role) else 16

        event(
            r,
            node,
            "skill.loaded",
            "running",
            ram=ram,
            skill="device-v1",
            pos=2,
        )

    # 节点2：模拟库存查询工具

    elif i == 2:

        if d["mode"] == "deny":

            event(
                r,
                node,
                "policy.denied",
                "denied",
                tool_calls=0,
                skipped=steps[3:],
            )

        else:

            available = state["ram"] == 16

            event(
                r,
                node,
                "tool.result",
                "running",
                tool_calls=1,
                stock=available,
                skipped=([steps[3]] if available else []),
                pos=(4 if available else 3),
            )

    # 节点3：等待人工审批

    elif i == 3:

        event(
            r,
            node,
            "interrupt",
            "waiting_approval",
            interrupt={
                "node": node,
                "message": "请确认是否批准。可选择建议项，也可以直接输入批准、驳回或补充说明。",
                "options": [
                    {
                        "label": "批准",
                        "value": "approve",
                    },
                    {
                        "label": "驳回",
                        "value": "reject",
                    },
                ],
            },
        )

    # 节点4：生成最终建议

    else:

        event(
            r,
            node,
            "end",
            "completed",
            result=("预约领用" if state["stock"] else "建议采购"),
        )


# =====================================================
# 11. 后台自动推进任务
# =====================================================


async def drive(
    key,
    user,
    rev,
):

    while True:

        await asyncio.sleep(delay)

        async with SessionLocal.begin() as db:

            r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

            # 用户暂停、取消或版本变化后
            # 原来的执行循环必须退出

            if not r or r.doc["rev"] != rev or r.doc["status"] != "running":

                return

            advance(r)

            rev = r.doc["rev"]

            if r.doc["status"] != "running":

                return


# =====================================================
# 12. 创建演练任务
# =====================================================


@router.post("/lab")
async def start(
    request: Request,
    bg: BackgroundTasks,
    mode: Literal[
        "normal",
        "deny",
    ] = "normal",
    user=Depends(viewer),
):

    key = await create(
        user,
        request,
        "设备申请 · 演练",
        mode,
    )

    bg.add_task(
        drive,
        key,
        user,
        1,
    )

    return {"id": key}


# =====================================================
# 13. 人工操作协议
# =====================================================


class Command(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
    )

    rev: int

    action: Literal[
        "frontend",
        "design",
        "pause",
        "resume",
        "approve",
        "reject",
        "cancel",
        "step",
        "input",
        "retry",
        "rerun",
        "fork",
    ]

    node: str | None = None

    value: Any = None


replay_actions = {
    "retry",
    "rerun",
    "fork",
}

drop_after = {
    0: [
        "role",
        "role_input",
        "ram",
        "skill",
        "stock",
        "tool_calls",
        "decision",
        "comment",
        "result",
        "skipped",
        "cancelled",
        "interrupt",
    ],
    1: [
        "ram",
        "skill",
        "stock",
        "tool_calls",
        "decision",
        "comment",
        "result",
        "skipped",
        "cancelled",
        "interrupt",
    ],
    2: [
        "stock",
        "tool_calls",
        "decision",
        "comment",
        "result",
        "skipped",
        "cancelled",
        "interrupt",
    ],
    3: [
        "decision",
        "comment",
        "result",
        "skipped",
        "cancelled",
        "interrupt",
    ],
    4: [
        "result",
        "cancelled",
        "interrupt",
    ],
}


def as_text(value, fallback):

    if isinstance(value, dict):

        for key in (
            "role",
            "decision",
            "value",
            "input",
            "text",
            "comment",
        ):

            if value.get(key) not in (None, ""):

                return str(value.get(key)).strip(), value

        return (
            json.dumps(
                value,
                ensure_ascii=False,
            ),
            value,
        )

    if value is None:

        return fallback, {}

    text = str(value).strip()

    if not text:

        return fallback, {}

    if text[:1] in "{[":

        try:

            parsed = json.loads(text)

        except Exception:

            parsed = None

        if isinstance(parsed, dict):

            return as_text(parsed, fallback)

    return text, {"text": text}


def as_role(text):

    raw = text.strip()

    low = raw.lower()

    if low in {"design", "设计"} or "设计" in raw:

        return "design"

    if low in {"frontend", "前端"} or "前端" in raw:

        return "frontend"

    if low in {"hrbp"} or "hrbp" in low:

        return "HRBP"

    if low in {"hr", "人事", "人力资源"} or raw in {"HR", "人事"}:

        return "HR"

    return raw


def as_decision(text):

    raw = text.strip()

    low = raw.lower()

    if (
        low
        in {
            "approve",
            "approved",
            "yes",
            "批准",
            "同意",
            "通过",
        }
        or "批准" in raw
        or "同意" in raw
    ):

        return "approve"

    if (
        low
        in {
            "reject",
            "rejected",
            "no",
            "驳回",
            "拒绝",
            "不通过",
        }
        or "驳回" in raw
        or "拒绝" in raw
    ):

        return "reject"

    return None


def node_index(node):

    if node in (None, "", "__start__", "入口"):

        return 0

    if node == "__end__":

        raise HTTPException(
            status_code=409,
            detail="结束节点不能重试或 fork",
        )

    if node not in steps:

        raise HTTPException(
            status_code=409,
            detail="未知节点",
        )

    return steps.index(node)


def restore_state(doc, index):

    target = steps[index]

    events = doc["events"]

    snapshot = None

    for i, item in enumerate(events):

        if item["node"] == target:

            snapshot = events[i - 1]["snapshot"] if i else {"pos": 0}

            break

    state = dict(snapshot or doc["state"])

    for key in drop_after[index]:

        state.pop(key, None)

    state["pos"] = index

    return state


async def spawn(
    user,
    request,
    source,
    mode,
    state,
    node,
    status,
):

    key = await create(
        user,
        request,
        "设备申请 · 演练",
        mode,
        parent=source,
        fork=node,
    )

    async with SessionLocal.begin() as db:

        r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

        r.doc["state"].update(state)

        event(
            r,
            node,
            "fork",
            status,
            user.user_id,
            **state,
        )

        flag_modified(r, "doc")

        return key, r.doc["rev"], r.doc["status"]


# =====================================================
# 14. 用户干预与任务控制
# =====================================================


@router.post("/{key}/command")
async def control(
    key: str,
    body: Command,
    request: Request,
    bg: BackgroundTasks,
    user=Depends(viewer),
):

    replay = body.action in replay_actions

    async with SessionLocal.begin() as db:

        r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

        if not r:

            raise HTTPException(status_code=404)

        d = r.doc
        if d["mode"] == "handoff":

            raise HTTPException(
                409,
                "请使用 Handoff 专用恢复接口",
            )
        action = body.action

        status = d["status"]

        # Planner 独立控制分支

        if d["mode"] == "plan":

            if action != "cancel" or status != "running" or body.rev != d["rev"]:

                raise HTTPException(
                    409,
                    "只可取消当前运行版本",
                )

            stop_plan(
                r,
                "cancelled",
                "已取消，后续节点已跳过",
                user.user_id,
            )

            return d

        # 真实业务任务不能使用演练控制器修改

        if (
            d["mode"] == "live"
            or d["rev"] != body.rev
            or (status in terminal and not replay)
        ):

            raise HTTPException(
                status_code=409,
                detail="任务状态已经变化",
            )

        i = d["state"].get("pos", 0)

        def act(
            new_status,
            **patch,
        ):

            event(
                r,
                steps[i],
                action,
                new_status,
                user.user_id,
                **patch,
            )

        if action in ("rerun", "fork"):

            mode = (
                d["mode"]
                if d["mode"]
                in (
                    "normal",
                    "deny",
                )
                else "normal"
            )

            source_state = dict(d["state"])

            source_node = body.node

        elif action == "retry":

            index = node_index(body.node or steps[min(i, len(steps) - 1)])

            state = restore_state(d, index)

            d["state"] = state

            event(
                r,
                steps[index],
                "retry",
                "running",
                user.user_id,
                retry=steps[index],
                pos=index,
            )

        # 主动取消

        elif action == "cancel":

            act(
                "cancelled",
                cancelled=steps[i],
                skipped=steps[i + 1 :],
            )

        # 暂停

        elif action == "pause" and status == "running":

            act("paused")

        # 继续

        elif action == "resume" and status == "paused":

            act("running")

        # 手动推进

        elif action == "step" and status == "running":

            advance(r)

        # 补充岗位：建议项或自由输入

        elif status == "waiting_input" and action in (
            "frontend",
            "design",
            "input",
        ):

            text, _payload = as_text(
                body.value,
                action if action != "input" else "",
            )

            if not text:

                raise HTTPException(
                    status_code=409,
                    detail="请输入岗位信息",
                )

            role = action if action in ("frontend", "design") else as_role(text)

            act(
                "running",
                role=role,
                role_input=text,
                pos=1,
                interrupt=None,
            )

        # 人工审批：建议项或自由输入

        elif status == "waiting_approval" and action in (
            "approve",
            "reject",
            "input",
        ):

            required = {
                "review:read",
                "review:approve",
            }

            if not required.issubset(user.permissions):

                raise HTTPException(status_code=403)

            text, _payload = as_text(
                body.value,
                action if action != "input" else "",
            )

            decision = action if action in ("approve", "reject") else as_decision(text)

            if not decision:

                raise HTTPException(
                    status_code=409,
                    detail="请输入批准或驳回，也可以附带说明",
                )

            if decision == "approve":

                act(
                    "running",
                    decision=decision,
                    comment=text,
                    pos=4,
                    interrupt=None,
                )

            else:

                act(
                    "rejected",
                    decision=decision,
                    comment=text,
                    skipped=steps[4:],
                    interrupt=None,
                )

        else:

            raise HTTPException(
                status_code=409,
                detail="当前状态不允许该操作",
            )

        current = dict(d)

    if action == "rerun":

        new_id = await create(
            user,
            request,
            "设备申请 · 演练",
            mode,
            parent=key,
            rerun=True,
        )

        bg.add_task(
            drive,
            new_id,
            user,
            1,
        )

        return {"id": new_id}

    if action == "fork":

        index = node_index(source_node)

        state = restore_state(
            {
                "events": current["events"],
                "state": source_state,
            },
            index,
        )

        waiting = {
            0: "waiting_input",
            3: "waiting_approval",
        }.get(index, "running")

        if waiting == "waiting_input":

            state["interrupt"] = {
                "node": steps[index],
                "message": "请选择你的岗位。可选前端、设计、HR、HRBP，也可以直接输入其他岗位。",
                "options": [
                    {
                        "label": "前端 · 16GB",
                        "value": "frontend",
                    },
                    {
                        "label": "设计 · 32GB",
                        "value": "design",
                    },
                    {
                        "label": "HR",
                        "value": "HR",
                    },
                    {
                        "label": "HRBP",
                        "value": "HRBP",
                    },
                ],
            }

        elif waiting == "waiting_approval":

            state["interrupt"] = {
                "node": steps[index],
                "message": "请确认是否批准。可选择建议项，也可以直接输入批准、驳回或补充说明。",
                "options": [
                    {
                        "label": "批准",
                        "value": "approve",
                    },
                    {
                        "label": "驳回",
                        "value": "reject",
                    },
                ],
            }

        new_id, rev, new_status = await spawn(
            user,
            request,
            key,
            mode,
            state,
            steps[index],
            waiting,
        )

        if new_status == "running":

            bg.add_task(
                drive,
                new_id,
                user,
                rev,
            )

        return {"id": new_id}

    # 只有重新进入running才启动新的推进任务

    if current["status"] == "running":

        bg.add_task(
            drive,
            key,
            user,
            current["rev"],
        )

    return current


# =====================================================
# 15. 真实Agent调用观测入口
# =====================================================


async def observed(
    request,
    user,
    agent,
    invoke,
    payload=None,
    language=None,
):

    initial = {}

    if payload:
        initial["input"] = payload
        initial.update(payload)

    if language:
        initial["language"] = language

    try:

        key = await create(
            user,
            request,
            agent,
            "live",
            **initial,
        )

    except Exception:

        logging.exception("Trace start failed")

        # 观测异常时仍然允许业务执行
        return await invoke()

    try:

        result = await invoke()

    except Exception as exc:

        code = getattr(
            exc,
            "status_code",
            500,
        )

        await finish(
            key,
            user,
            agent,
            "denied" if code == 403 else "failed",
            code=code,
        )

        raise

    status = result.status

    if agent == "secure-review" and status == "waiting_input" and result.thread_id:

        status = "waiting_approval"

    await finish(
        key,
        user,
        agent,
        status,
        result.thread_id,
        output=result.output,
    )

    return result


# =====================================================
# 16. 真实Agent执行结果记录
# =====================================================


async def finish(
    key,
    user,
    agent,
    status,
    thread=None,
    code=None,
    output=None,
):

    try:

        async with SessionLocal.begin() as db:

            r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

            r.thread = thread

            extra = dict(output or {})

            event(
                r,
                agent,
                "agent.return",
                status,
                thread=thread,
                http_error=code,
                **extra,
            )

    except Exception:

        logging.exception("Trace finish failed")


# =====================================================
# 17. 真实人工审批恢复结果
# =====================================================


async def reviewed(
    user,
    thread,
    decision,
):

    try:

        async with SessionLocal.begin() as db:

            r = await db.scalar(
                select(Run)
                .where(
                    Run.tenant == user.tenant_id,
                    Run.thread == str(thread),
                )
                .with_for_update()
            )

            if (
                r
                and r.doc["name"] == "secure-review"
                and r.doc["status"] == "waiting_approval"
            ):

                event(
                    r,
                    "human_review",
                    "resume",
                    ("completed" if decision == "approve" else "rejected"),
                    user.user_id,
                    decision=decision,
                    phase=("completed" if decision == "approve" else "rejected"),
                )

    except Exception:

        logging.exception("Trace resume failed")


# =====================================================
# 18. 动态任务规划请求
# =====================================================


class PlanBody(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    text: str = Field(
        min_length=1,
        max_length=300,
    )

    token_budget: int = Field(
        default=10000,
        ge=500,
        le=12000,
        strict=True,
    )

    remember: dict[Name, str] = Field(
        default_factory=dict,
    )
    live: bool = Field(
        default=False,
        strict=True,
    )

    concurrency: int = Field(
        default=2,
        ge=1,
        le=2,
        strict=True,
    )

    scenario: Literal[
        "normal",
        "device_fail",
        "device_timeout",
        "hr_fail",
    ] = "normal"


# =====================================================
# 19. 统一停止规划任务
# =====================================================


def stop_plan(
    r,
    status,
    message,
    actor,
):

    states = dict(
        r.doc["state"].get(
            "states",
            {},
        )
    )

    for name, old in states.items():

        if old == "running":

            states[name] = status

        elif old == "pending":

            states[name] = "skipped"

    event(
        r,
        "runtime",
        "plan.stop",
        status,
        actor,
        states=states,
        frame={
            "message": message,
        },
    )


# =====================================================
# 20. Planner 后台执行
# =====================================================


async def run_plan(
    key,
    user,
    request_id,
    body,
):

    # =================================================
    # 1. 创建可信的记忆命名空间
    # =================================================

    def namespace(
        name,
        role,
    ):

        return {
            "tenant": user.tenant_id,
            "owner": user.user_id,
            "live": body.live,
            "role": role,
            "agent": name,
        }

    # =================================================
    # 2. 读取独立子代理记忆
    # =================================================

    async def recall(
        name,
        role,
    ):

        # 本次请求显式指定偏好

        if name in body.remember:

            value = body.remember[name]

            if value == "clear":

                return None, "clear"

            return value, "override"

        # 读取数据库长期记忆

        async with SessionLocal() as db:

            row = await db.get(
                Pref,
                namespace(
                    name,
                    role,
                ),
            )

            if (
                row
                and row.expires > datetime.now(timezone.utc)
                and row.choice in CAT[name]
            ):

                return row.choice, "hit"

        return None, "miss"

    # =================================================
    # 3. 保存独立子代理偏好
    # =================================================

    async def save_choices(db):

        role = "前端" if "前端" in body.text else "设计"

        for name, value in sorted(body.remember.items()):

            key = namespace(
                name,
                role,
            )

            # 用户明确要求清除偏好

            if value == "clear":

                await db.execute(delete(Pref).filter_by(**key))

                continue

            # 设置30天有效期

            update = {
                "choice": value,
                "expires": (datetime.now(timezone.utc) + timedelta(days=30)),
            }

            # PostgreSQL UPSERT

            stmt = insert(Pref).values(
                **key,
                **update,
            )

            await db.execute(
                stmt.on_conflict_do_update(
                    index_elements=list(key),
                    set_=update,
                )
            )

    async def emit(
        node,
        kind,
        phase,
        status="running",
        dag=None,
        **info,
    ):

        async with SessionLocal.begin() as db:

            r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

            # 保护已经取消或结束的任务

            if not r or r.doc["status"] != "running":

                return False

            # 只有整条任务成功，才持久化显式偏好

            if kind == "plan.end" and status == "completed" and body.remember:

                await save_choices(db)

                info["message"] += "\n偏好已更新 · " + "、".join(sorted(body.remember))

            s = r.doc["state"]

            states = dict(s["states"])

            # 首次规划完成，初始化所有任务状态

            if dag:

                states.update(
                    {
                        name: "pending"
                        for name in [
                            *dag["deps"],
                            "summary",
                        ]
                    }
                )

            states[node] = phase

            # 失败后跳过剩余未执行节点

            if status == "failed":

                states = {
                    name: ("skipped" if value == "pending" else value)
                    for name, value in states.items()
                }

            # 使用原有event与snapshot机制

            event(
                r,
                node,
                kind,
                status,
                node,
                states=states,
                dag=(dag or s.get("dag")),
                frame={
                    "phase": phase,
                    **info,
                },
            )

            return True

    try:

        # 整个规划任务最长执行100秒

        async with asyncio.timeout(100):

            if body.live:

                async with AsyncOpenAI(
                    api_key=os.environ["AGENT_LLM_API_KEY"],
                    base_url=os.environ["AGENT_LLM_BASE_URL"],
                    timeout=18,
                    max_retries=0,
                ) as client:

                    await execute(
                        body.text,
                        request_id,
                        key,
                        emit,
                        client,
                        concurrency=body.concurrency,
                        token_budget=body.token_budget,
                        recall=recall,
                    )

            else:

                await execute(
                    body.text,
                    request_id,
                    key,
                    emit,
                    concurrency=body.concurrency,
                    scenario=body.scenario,
                    token_budget=body.token_budget,
                    recall=recall,
                )
    except Exception as exc:

        async with SessionLocal.begin() as db:

            r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

            if r and r.doc["status"] == "running":

                stop_plan(
                    r,
                    "failed",
                    type(exc).__name__,
                    "runtime",
                )


# =====================================================
# 21. 创建Planner运行任务
# =====================================================


@router.post(
    "/plan",
    status_code=202,
)
async def start_plan(
    body: PlanBody,
    request: Request,
    bg: BackgroundTasks,
    user=Depends(viewer),
):
    # 提取允许进入规划和观测系统的目标
    goal = safe_goal(body.text)

    # 检查记忆是否属于当前业务范围
    for name, choice in body.remember.items():
        if (name != "hr" and WORDS[name] not in goal) or (
            choice != "clear" and choice not in CAT[name]
        ):

            raise HTTPException(
                422,
                "偏好必须属于本次任务及其选项目录",
            )

    if body.live and body.scenario != "normal":
        raise HTTPException(
            422,
            "故障演练仅支持离线模式",
        )
    # 防止未经开启的真实模型调用

    if body.live and os.getenv("STUDIO_PLAN_LIVE") != "1":

        raise HTTPException(
            403,
            "未开放模型调用",
        )

    key = await create(
        user,
        request,
        "入职规划",
        "plan",
        goal=goal,
        token_budget=body.token_budget,
        live=body.live,
        concurrency=body.concurrency,
        scenario=body.scenario,
        states={
            "planner": "running",
        },
    )

    bg.add_task(
        run_plan,
        key,
        user,
        request.state.request_id,
        body,
    )

    return {
        "id": key,
    }


# =====================================================
# 22. Day04-07 Handoff 观测
# =====================================================

from langgraph.checkpoint.memory import InMemorySaver

from langgraph.types import Command as Resume07

from scripts.labs import day04_07 as lab07

# 为后台运行的 Graph 提供检查点
graph07 = lab07.builder.compile(
    checkpointer=InMemorySaver(),
)


# 发起任务
class Start07(BaseModel):

    role: Literal[
        "frontend",
        "design",
        "test",
    ]


# 恢复任务
class Reply07(BaseModel):

    choice: Literal[
        "loan",
        "wait",
        "bad",
    ]

    rev: int


# =====================================================
# 23. Handoff 后台执行器
# =====================================================


async def drive07(
    key,
    user,
    role,
    choice=None,
):

    # Trace ID 同时作为本次 Graph 的 thread_id
    cfg = {
        "configurable": {
            "thread_id": key,
        }
    }

    # 当前运行独立的 RPC 记录
    calls = []

    token = lab07.calls07.set(calls)

    # ---------------------------------------------
    # 保存节点事件与状态快照
    # ---------------------------------------------

    async def emit(
        node,
        kind,
        status="running",
        **data,
    ):

        async with SessionLocal.begin() as db:

            row = await db.scalar(scope(user).where(Run.id == key).with_for_update())

            if not row or row.doc["status"] != "running":

                raise RuntimeError("RUN_CHANGED")

            event(
                row,
                node,
                kind,
                status,
                rpc=list(calls),
                **data,
            )

        # 当前节点的 RPC 已保存
        calls.clear()

    try:

        # -----------------------------------------
        # 一键执行上一课自动化验收
        # -----------------------------------------

        if role == "test":

            if not __debug__:

                raise RuntimeError("需要启用 assert")

            await lab07.test()

            await emit(
                "test",
                "全部断言通过",
                "completed",
            )

            return

        # -----------------------------------------
        # 判断是新任务还是恢复任务
        # -----------------------------------------

        value = (
            {"role": role}
            if choice is None
            else Resume07(
                resume={
                    "choice": choice,
                }
            )
        )

        # -----------------------------------------
        # 逐节点监听真实 Graph 执行结果
        # -----------------------------------------

        async for chunk in graph07.astream(
            value,
            cfg,
            stream_mode="updates",
        ):

            for node, patch in chunk.items():

                if node != "__interrupt__":

                    await emit(
                        node,
                        "节点完成",
                        **(patch or {}),
                    )

        # -----------------------------------------
        # 获取实际检查点状态
        # -----------------------------------------

        snap = await graph07.aget_state(cfg)

        s = snap.values

        # IT 正在等待员工回答
        if snap.next == ("ask",) and s.get("ticket") and s.get("owner") == "it":

            await emit(
                "ask",
                "等待员工选择",
                "waiting_input",
                **s,
            )

        # HR 已经完成业务
        elif (
            not snap.next
            and s.get("answer")
            and not s.get("ticket")
            and s.get("owner") == "hr"
        ):

            await emit(
                "HR",
                "已归档",
                "completed",
                **s,
            )

        else:

            raise RuntimeError(
                "UNEXPECTED_STATE",
            )

    except Exception as exc:

        await emit(
            "runtime",
            type(exc).__name__,
            "failed",
        )

    finally:

        # 清理请求上下文
        lab07.calls07.reset(token)


# =====================================================
# 24. 发起 Handoff 任务
# =====================================================


@router.post(
    "/handoff/start",
    status_code=202,
)
async def start07(
    body: Start07,
    request: Request,
    bg: BackgroundTasks,
    user=Depends(viewer),
):

    if not lab07.KEY:

        raise HTTPException(
            403,
            "未开启第 07 课",
        )

    # 创建观测记录
    key = await create(
        user,
        request,
        "07 · " + body.role,
        "handoff",
        role=body.role,
    )

    # 后台异步执行
    bg.add_task(
        drive07,
        key,
        user,
        body.role,
    )

    # 立即返回 Trace ID
    return {
        "id": key,
    }


# =====================================================
# 25. 恢复 Handoff 任务
# =====================================================


@router.post(
    "/{key}/handoff",
    status_code=202,
)
async def reply07(
    key: str,
    body: Reply07,
    bg: BackgroundTasks,
    user=Depends(viewer),
):

    async with SessionLocal.begin() as db:

        # 租户隔离 + 用户隔离 + 数据库行锁
        row = await db.scalar(scope(user).where(Run.id == key).with_for_update())

        if not row or row.doc["mode"] != "handoff":

            raise HTTPException(404)

        d = row.doc

        # 防止重复提交
        if d["status"] != "waiting_input" or d["rev"] != body.rev:

            raise HTTPException(
                409,
                "请刷新后重试",
            )

        # 校验真实 Graph 检查点
        snap = await graph07.aget_state(
            {
                "configurable": {
                    "thread_id": key,
                }
            }
        )

        if snap.next != ("ask",) or snap.values.get("ticket") != d["state"].get(
            "ticket"
        ):

            raise HTTPException(
                409,
                "检查点已失效，请重新发起",
            )

        # 记录用户恢复操作
        event(
            row,
            "员工",
            "resume",
            "running",
            user.user_id,
            submitted=body.choice,
            rpc=[],
        )

    # 事务提交以后恢复执行
    bg.add_task(
        drive07,
        key,
        user,
        "design",
        body.choice,
    )

    return {
        "id": key,
    }
