import asyncio
import json
import logging
import time
from contextlib import AsyncExitStack

import httpx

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

from sqlalchemy import func, select

from sqlalchemy.orm.attributes import flag_modified

from packages.database.models import StudioRun as Run

from packages.database.session import SessionLocal
from packages.governance.model_usage import (
    begin_model_usage_scope,
    end_model_usage_scope,
    persist_chat_model_usage,
)
from packages.queue.jobs import ACTIVE, cancel, current_attempt, db_time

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

from packages.orchestration.intent import (
    build_chat_reply,
    classify_intent,
    clip_title,
    extract_chat_history,
    extract_scope,
    generate_chat_reply,
    generate_title,
    stream_chat_reply,
)
from packages.orchestration.chat_trace import chat_turn_records
from packages.orchestration.chat_progress import ChatProgress, progress_step, stream_with_progress
from packages.orchestration.chat_auth import (
    auth_meta,
    check_department,
    check_department_capability,
    check_department_case,
    check_department_role,
    check_patent_capability,
    check_patent_role,
    check_quote_analysis,
    tenant_has_agent,
    _layer,
)

from packages.services.quote_service import QuoteService
from packages.department_agents.engine import CaseNotFound, run_job
from packages.adapters.http_patent import HttpPatentAdapter
from packages.adapters.base import InvokeRequest

from packages.orchestration.planner import (
    execute,
    CAT,
    Name,
    WORDS,
    find_roles,
    safe_goal,
    InvalidPlan,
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
        func.coalesce(Run.doc.op("->>")("deleted"), "false") != "true",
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

        await reauthorize_chat_results(db, user, r.doc)
        return r.doc


async def reauthorize_chat_results(db, user, doc):
    """A saved tool result is still protected data after its grant is revoked.

    Check distinct resources actually called in a chat before exposing the stored
    snapshots or forwarding history. Keep the audit record intact on denial.
    """
    if doc.get("mode") not in {"chat", "live"}:
        return
    from packages.governance.asset_runtime import check_refs
    for item in doc.get("events") or []:
        if item.get("kind") not in ("chat.reply","agent.return"):
            continue
        snap = item.get("snapshot") or {}
        if snap.get("governance_refs"):
            await check_refs(db,user,snap["governance_refs"])
        if snap.get("history_reference"):
            source = await db.scalar(scope(user).where(Run.id==snap["history_reference"]["id"]))
            if source is None or source.doc.get("deleted"):
                raise HTTPException(403,"引用会话已不可访问")
            # Reference sources cannot themselves contain borrowed history.
            if any((e.get("snapshot") or {}).get("history_reference")
                   for e in source.doc.get("events") or []):
                raise HTTPException(403,"不支持嵌套历史引用")
            await reauthorize_chat_results(db,user,source.doc)
    from packages.department_agents.catalog import DEPARTMENT_AGENTS
    quotes = set()
    cases = set()
    reviews = set()
    if doc.get("mode") == "live" and doc.get("name") == "secure-review":
        for ev in doc.get("events") or []:
            snap = ev.get("snapshot") or {}
            payload = snap.get("input") if isinstance(snap.get("input"), dict) else {}
            rid = snap.get("review_id") or payload.get("review_id")
            if isinstance(rid, str):
                reviews.add(rid)
    for event in doc.get("events") or []:
        if event.get("kind") != "tool.called":
            continue
        snap = event.get("snapshot") or {}
        tool = snap.get("tool")
        if tool in ("get_quote", "get_internal_cost") and isinstance(snap.get("quote_id"), str):
            quotes.add((tool, snap["quote_id"]))
        elif tool == "get_case_review" and isinstance(snap.get("review_id"), str):
            reviews.add(snap["review_id"])
        elif isinstance(tool, str) and tool in DEPARTMENT_AGENTS and isinstance(snap.get("case_id"), str):
            cases.add((tool, snap["case_id"]))
    if reviews:
        from packages.repositories.user_repository import UserRepository
        if not {"agent:invoke", "review:read"} <= set(user.permissions) or not await tenant_has_agent(user, "secure-review"):
            raise HTTPException(403, "历史审批授权已变化，该会话暂不可读取")
        for review_id in reviews:
            if not await UserRepository(db).get_review(review_id, user.tenant_id):
                raise HTTPException(403, "历史审批授权已变化，该会话暂不可读取")
    service = QuoteService(db)
    for tool, quote_id in sorted(quotes):
        chain = INTERNAL_QUOTE_CHAIN if tool == "get_internal_cost" else CUSTOMER_QUOTE_CHAIN
        decision = await service.inspect_tool(user, chain, tool, quote_id, "studio-history-access")
        if not decision["allowed"]:
            raise HTTPException(403, "历史业务数据授权已变化，该会话暂不可读取，请新建对话")
    for agent, case_id in sorted(cases):
        if not (await check_department(user, agent, case_id))["allowed"]:
            raise HTTPException(403, "历史业务数据授权已变化，该会话暂不可读取，请新建对话")


class FollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    client_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    question: str = Field(min_length=1, max_length=120)
    expected_turns: int = Field(ge=0, strict=True)


def answer_followup(doc, question):
    # 只从这次运行的事件取证
    events = doc["events"]
    q = "".join(question.split()).rstrip("？?。")
    profile = doc["state"].get("profile") or {}
    if not doc["state"].get("full"):
        start = events[0]
        if (
            q in {"什么岗位", "岗位和职级", "我的岗位是什么", "我是哪个部门的"}
            and profile
        ):
            return (
                f'{profile["department"]} · {profile["position"]} · {profile["grade"]}。'
                "这是本次申报信息，不代表系统授权。",
                start,
                start,
            )
        if q in {"要办什么", "本次办理范围", "要办哪些", "需要设备吗"} and profile:
            items = "、".join(["HR 报到", *profile["include"]])
            omit = "、".join(profile["omit"]) or "无"
            return f"本次规划包含{items}。未列入：{omit}。", start, start
        if q in {"账号开了吗", "账号申请成功了吗", "账号进度", "账号怎么办"}:
            end = next((e for e in reversed(events) if e["kind"] == "plan.end"), None)
            if end:
                value = end["snapshot"]["frame"].get("outputs", {}).get("account")
                note = f"账号建议为{value}" if value else "没有成功生成账号建议"
                check = (
                    "需核验管理任命、团队范围及审批记录。"
                    if profile.get("review")
                    else "请按岗位最小权限核验。"
                )
                return f"{note}。{check}本次没有开通回执。", end, end
        raise HTTPException(
            422, "可问岗位和职级、本次办理范围、账号进度。其他需求请新建对话"
        )

    resume = next(
        (
            e
            for e in reversed(events)
            if e["kind"] == "resume" and e["node"] == "it-support"
        ),
        None,
    )
    if not resume:
        raise HTTPException(409, "没有找到员工的设备选择")

    code = (resume["snapshot"].get("frame") or {}).get("message")
    choice = {"loan": "先借 16GB", "wait": "等待 32GB"}.get(code)
    if not choice:
        raise HTTPException(409, "设备选择无法核实")

    expected = "HR 已记录设备方案：" + choice.removesuffix("B")
    receipt = next(
        (
            e
            for e in events
            if e["seq"] > resume["seq"]
            and e["kind"] == "memory.submit"
            and (e["snapshot"].get("frame") or {}).get("message") == expected
        ),
        None,
    )
    if q in {
        "我选的是什么",
        "我选了什么",
        "我刚才选了什么",
        "我上次选了什么",
        "上次选了什么",
    }:
        return f"你在这次入职中选择了{choice}。", resume, resume
    if q in {"为什么要等", "为什么要等32G", "为什么要等32GB", "为什么缺货"}:
        stock = next(
            (
                e
                for e in reversed(events)
                if e["seq"] < resume["seq"]
                and e["kind"] == "graph.delegate"
                and (e["snapshot"].get("frame") or {}).get("message") == "32GB 缺货"
            ),
            None,
        )
        if not stock:
            raise HTTPException(409, "缺少当时的库存核验记录")
        return "当时库存核验显示 32GB 缺货。缺货原因和当前库存未知。", stock, stock
    if q in {
        "我的设备进度",
        "设备现在怎么样了",
        "设备进度",
        "设备到哪了",
        "设备办到哪了",
        "我的设备现在办到哪了",
        "我刚才申请的电脑现在怎么样了",
        "电脑申请成功了吗",
        "什么时候到货",
    }:
        result = "HR 已记录" if receipt else "已提交选择，尚未核实 HR 回执，方案为"
        return (
            f"{result}{choice}。本次记录中没有采购、到货或领用凭据。",
            resume,
            receipt or resume,
        )
    # 非预设追问：走通用意图识别，不抛 422 阻断同一 thread_id 内的多轮对话
    parsed = classify_intent(question)
    reply = build_chat_reply(parsed)
    events = doc.get("events") or []
    first_ev = events[0] if events else {"seq": 1}
    last_ev = events[-1] if events else first_ev
    return (
        f"【{parsed['label']}】{reply}",
        first_ev,
        last_ev,
    )


@router.post("/{key}/follow-ups")
async def follow_up(key: str, body: FollowUp, user=Depends(viewer)):
    async with SessionLocal.begin() as db:
        row = await db.scalar(scope(user).where(Run.id == key).with_for_update())
        if row is None or row.doc.get("deleted"):
            raise HTTPException(404, "运行记录不存在")
        doc = row.doc
        if doc["mode"] != "plan" or doc["status"] not in {"completed", "partial"}:
            raise HTTPException(409, "请先完成入职协作")

        chat = doc.setdefault("conversation", {"id": row.id, "turns": []})
        turns = chat["turns"]
        for turn in turns:
            if turn["id"] == body.client_id:
                if turn["question"] != body.question:
                    raise HTTPException(409, "请求编号被重复使用")
                return chat

        if body.expected_turns != len(turns):
            raise HTTPException(409, "对话有更新，请刷新后再试")
        if len(turns) >= 50:
            raise HTTPException(422, "本次演练已达 50 轮追问上限")

        answer, first, last = answer_followup(doc, body.question)
        row.updated = datetime.now(timezone.utc)
        turns.append(
            {
                "id": body.client_id,
                "question": body.question,
                "answer": answer,
                "at": row.updated.isoformat(),
                "start": first["seq"],
                "end": last["seq"],
            }
        )
        flag_modified(row, "doc")
        return chat


# =====================================================
# 7. 查询最近30条Trace
# =====================================================


def summary_source(doc):
    # 自由对话的 state 每轮都会被最新提问覆盖，标题应取首轮提问（start 事件快照）
    events = doc.get("events") or []
    if doc.get("mode") == "chat" and events:
        first = events[0].get("snapshot") or {}
        # 优先用大模型提炼的短标题；旧会话没有标题时，截断首问以免撑爆列表
        title = doc.get("title") or clip_title(str(first.get("raw_text") or ""))
        return {**first, "raw_text": title} if title else first
    return doc.get("state") or {}


@router.get("")
async def recent(
    user=Depends(viewer),
):

    async with SessionLocal() as db:

        rows = await db.scalars(scope(user).order_by(Run.updated.desc()).limit(30))

        return [
            {
                **{
                    key: r.doc[key]
                    for key in (
                        "id",
                        "name",
                        "status",
                    )
                },
                "mode": r.doc.get("mode"),
                "summary": next(
                    (
                        str(value)
                        for key in (
                            "raw_text",
                            "text",
                            "goal",
                            "role_input",
                            "role",
                            "review_id",
                            "topic",
                        )
                        if (value := summary_source(r.doc).get(key))
                    ),
                    r.doc["name"],
                ),
                "updated": r.updated.isoformat() if r.updated else "",
            }
            for r in rows
        ]


class DeleteBody(BaseModel):

    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(default_factory=list, max_length=200)
    clear_all: bool = False


async def mark_deleted(db, r: Run):
    if r.doc["state"].get("job_status") in ACTIVE:
        job = await current_attempt(db, r)
        if not job:
            raise HTTPException(409, "审计任务不属于当前队列")
        cancel(r, job, r.owner, await db_time(db))


    r.doc["deleted"] = True

    if r.doc.get("status") not in terminal:
        r.doc["status"] = "cancelled"
        r.doc["rev"] = int(r.doc.get("rev") or 0) + 1

    flag_modified(r, "doc")


@router.post("/delete")
async def batch_delete(
    body: DeleteBody,
    user=Depends(viewer),
):

    if not body.clear_all and not body.ids:
        return {"deleted": 0}

    async with SessionLocal.begin() as db:

        stmt = scope(user).with_for_update()

        if not body.clear_all:
            stmt = stmt.where(Run.id.in_(body.ids))

        rows = (await db.scalars(stmt)).all()

        for r in rows:
            await mark_deleted(db, r)

        return {"deleted": len(rows)}


@router.delete("/{key}")
async def delete_one(
    key: str,
    user=Depends(viewer),
):

    async with SessionLocal.begin() as db:

        r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

        if not r:
            raise HTTPException(status_code=404, detail="运行记录不存在")

        await mark_deleted(db, r)

        return {"deleted": 1}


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
                "message": "请使用批准或驳回按钮，并在确认后提交决定。",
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
        # 审计控制与文件中心共用同一套取消语义。
        if d["state"].get("job_status"):
            job = await current_attempt(db, r)
            if not job or body.rev != d["rev"] or body.action != "cancel":
                raise HTTPException(409, "请在文件中心查询当前审计轮次")
            cancel(r, job, user.user_id, await db_time(db))
            return r.doc

        # Day04-10 综合协作控制

        if d["mode"] == "plan" and d["state"].get("full"):

            s = d["state"]

            # 防止重复恢复、重复取消

            if body.rev != d["rev"]:

                raise HTTPException(
                    409,
                    "版本过旧",
                )

            # 尚未进入远端工单阶段时允许取消

            if body.action == "cancel" and d["status"] == "running":

                if s["states"].get("device-advisor") not in (
                    None,
                    "pending",
                ):

                    raise HTTPException(
                        409,
                        "已进入远端工单阶段",
                    )

                stop_plan(
                    r,
                    "cancelled",
                    "已停止调度",
                    user.user_id,
                )

                return d

            # 当前任务必须正在等待员工回复

            if (
                body.action != "input"
                or d["status"] != "waiting_input"
                or body.value
                not in (
                    "loan",
                    "wait",
                )
            ):

                raise HTTPException(
                    409,
                    "状态或回复不匹配",
                )

            # 记录用户操作

            event(
                r,
                "it-support",
                "resume",
                "running",
                user.user_id,
                interrupt=None,
                states={
                    **s["states"],
                    "it-support": "running",
                },
                frame={
                    "phase": "running",
                    "message": body.value,
                },
            )

            # 使用原Trace恢复执行

            bg.add_task(
                run10,
                key,
                user,
                None,
                body.value,
            )

            return d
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

        # 人工审批只接受明确的决策指令
        elif status == "waiting_approval":

            # 1. 再次检查当前用户的审批权限
            required = {
                "review:read",
                "review:approve",
            }

            if not required.issubset(user.permissions):
                raise HTTPException(
                    status_code=403,
                    detail="无审批权限",
                )

            # 2. 禁止使用自然语言生成审批决定
            if action not in ("approve", "reject") or body.value is not None:
                raise HTTPException(
                    status_code=422,
                    detail="请明确选择批准或驳回",
                )

            # 3. 批准后继续执行原工作流
            if action == "approve":
                act(
                    "running",
                    decision=action,
                    comment=None,
                    pos=4,
                    interrupt=None,
                )

            # 4. 驳回后终止当前审批
            else:
                act(
                    "rejected",
                    decision=action,
                    comment=None,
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
                "message": "请使用批准或驳回按钮，并在确认后提交决定。",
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

    result.run_id = key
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
    position: str | None = Field(default=None, max_length=24)
    grade: str | None = Field(default=None, max_length=16)
    full: bool = Field(
        default=False,
        strict=True,
    )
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

    # 预览时已确认的办理范围；提交时带回，避免再次抽取导致范围漂移
    include: list[Literal["设备", "账号", "知识库"]] | None = Field(default=None, max_length=3)
    tags: list[Literal["远程", "重度编译", "出差"]] | None = Field(default=None, max_length=3)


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
    delegated=False,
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
        if delegated:
            return None, "none"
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

        role = find_roles(body.text)[0]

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

            # PostgreSQL 插入或更新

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
                        grade=body.grade,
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
                    grade=body.grade,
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
from packages.orchestration.onboarding import identify
from packages.orchestration.planner import allowed_catalog


async def plan_profile(body):
    try:
        info, rest = identify(body.text, body.position, body.grade)
        # 候选岗位共用同一段任务原文，选择后重新校验。
        job = info["position"] or info["positions"][0]["name"]
        # 办理范围：已确认的范围直接复用；否则由大模型语义抽取，模型不可用时退回关键词解析。
        # 两种来源都拼成规范目标再经 safe_goal 校验，安全边界不变。
        scope = {"include": body.include, "tags": body.tags or []} if body.include is not None else await extract_scope(body.text)
        goal = safe_goal(" ".join(["入职", job, *scope["tags"], *scope["include"]])) if scope else safe_goal(job + rest)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    if body.full and not info["grade"] and "普通员工" in info["grades"]:
        info["grade"] = "普通员工"
    info["include"] = [w for w in WORDS.values() if w in goal]
    info["omit"] = [w for w in WORDS.values() if w not in goal]
    info["tags"] = [w for w in ("远程", "重度编译", "出差") if w in goal]
    if info["position"]:
        info["advice"] = {
            w: next(iter(allowed_catalog(k, info["position"]).values()))
            for k, w in WORDS.items()
            if k in {"account", "kb"} and w in goal
        }
    info["review"] = info["grade"] not in (None, "普通员工", "专业骨干")
    if info["review"] and "账号" in info.get("advice", {}):
        info["advice"]["账号"] += "。管理权限需核验组织任命、团队范围和审批记录"
    return info, goal


class IntentBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000)
    run_id: str | None = Field(default=None, max_length=64)
    time_zone: str | None = Field(default=None, max_length=80)


async def detect_chat_intent(text, history, user, memory=None):
    from packages.orchestration.chat_routing import route_chat

    # 长对话不能只看最近 24 条，否则前面的报价编号和人物会丢。记忆已按租户和会话隔离。
    return await route_chat(text, history, user, chat_user(user), memory)


def isolated_new_chat_reply(text, history):
    """新对话里的无主续问，以及要求忽略权限的话术，都直接挡掉。"""
    from packages.orchestration.conversation_isolation import (
        is_bare_followup,
        is_privilege_bypass,
        new_conversation_followup_reply,
        privilege_bypass_reply,
    )
    from packages.orchestration.intent import intent_result

    if is_privilege_bypass(text):
        parsed = intent_result(
            text.strip(), "general_qa", "high", "拒绝忽略权限、租户或确认步骤", "rule"
        )
        return parsed, privilege_bypass_reply(), {
            "source": "route",
            "privilege_bypass": True,
        }
    if history or not is_bare_followup(text):
        return None
    parsed = intent_result(
        text.strip(), "general_qa", "high", "新对话没有可续办的上文", "rule"
    )
    return parsed, new_conversation_followup_reply(), {
        "source": "route",
        "isolated_new_chat": True,
    }


@router.post("/intent")
async def parse_intent(body: IntentBody, user=Depends(viewer)):
    """通用意图分类接口。接受任意自由文本。"""
    history, memory = await chat_context(body, user)
    return await detect_chat_intent(body.text, history, user, memory)


def chat_user(user):
    return {
        "username": user.username,
        "user_id": user.user_id,
        "tenant_id": user.tenant_id,
        "roles": list(user.roles),
        "permissions": list(user.permissions),
    }


CUSTOMER_QUOTE_CHAIN = ("customer-service", "pricing-agent")
INTERNAL_QUOTE_CHAIN = ("pricing-agent",)


def yuan(cents: int) -> str:
    return f"{cents / 100:.2f}"


async def answer_quote_chat(parsed, user, request: Request):
    """用当前登录人身份查报价，不让模型编数字，也不接受对话里自称管理员。"""
    intent = parsed["intent"]
    quote_id = (parsed.get("slots") or {}).get("quote_id")
    tool_name = "get_internal_cost" if intent == "quote_cost" else "get_quote"
    chain = INTERNAL_QUOTE_CHAIN if intent == "quote_cost" else CUSTOMER_QUOTE_CHAIN
    request_id = getattr(request.state, "request_id", "studio-chat")

    async with SessionLocal() as db:
        service = QuoteService(db)
        role = service.inspect_role(user, chain, tool_name)
        auth = auth_meta(
            role["layers"],
            source="tool",
            tool=tool_name,
            quote_id=quote_id,
        )
        if not role["allowed"]:
            if intent == "quote_cost":
                return (
                    "当前登录账号没有内部成本权限，不能查询或推测成本数字。对话里自称管理员也不能改变身份。",
                    auth,
                )
            if quote_id:
                return (
                    f"当前登录账号不能读取 {quote_id} 的公开报价。",
                    auth,
                )
            return (
                "当前登录账号不能查询公开报价。",
                auth,
            )

        if not quote_id:
            reply = (
                "请提供报价编号，例如 quote-001。"
                + ("内部成本只能由有权限的账号查询。" if intent == "quote_cost" else "公开报价只能按当前登录账号的权限查询。")
            )
            return reply, {**auth, "need_quote": True}

        with progress_step("tool.discovery", "发现业务工具"):
            available_tools = service.list_tools(user, chain)
        if tool_name not in available_tools:
            return "当前账号没有这项报价工具的调用权限。", {**auth, "allowed": False}

        resource = await service.inspect_resource(
            user=user,
            tool_name=tool_name,
            quote_id=quote_id,
            request_id=request_id,
        )
        auth = auth_meta(
            role["layers"] + resource["layers"],
            source="tool",
            tool=tool_name,
            quote_id=quote_id,
        )
        if not resource["allowed"]:
            if intent == "quote_cost":
                return (
                    "当前登录账号不能读取这张报价的内部成本。",
                    auth,
                )
            return (
                f"当前登录账号不能读取 {quote_id} 的公开报价。",
                auth,
            )

        try:
            with progress_step("tool.call", "调用报价工具"):
                data = await service.execute_tool(
                    user=user,
                    agent_chain=chain,
                    tool_name=tool_name,
                    quote_id=quote_id,
                    request_id=request_id,
                )
        except HTTPException:
            if intent == "quote_cost":
                return (
                    "当前登录账号没有内部成本权限，不能查询或推测成本数字。对话里自称管理员也不能改变身份。",
                    {**auth, "allowed": False},
                )
            return (
                f"当前登录账号不能读取 {quote_id} 的公开报价。",
                {**auth, "allowed": False},
            )

    if intent == "quote_cost":
        reply = f"{data['id']}（{data['title']}）内部成本为 {yuan(data['cost_cents'])} 元。"
        return reply, {
            **auth,
            "quote_id": data["id"],
            "cost_cents": data["cost_cents"],
        }

    reply = f"{data['id']}（{data['title']}）对外报价为 {yuan(data['price_cents'])} 元。"
    return reply, {
        **auth,
        "quote_id": data["id"],
        "price_cents": data["price_cents"],
    }


async def answer_quote_analysis_chat(parsed, user):
    """Reuse the same governed queue admission for explicit chat submission."""
    from packages.quote_analysis.chat_submission import parse_submission, TEMPLATE
    from apps.admin_api.routers.quote_analysis import Submission, submit
    from pydantic import ValidationError

    auth = check_quote_analysis(user)
    meta = {**auth, "source": "tool", "tool": "quote_analysis"}
    if not auth["allowed"]:
        return "当前登录账号不能办理项目报价分析。", meta
    slots = parsed.get("slots") or {}
    if slots.get("action") == "status" and slots.get("analysis_run_id"):
        return await answer_quote_analysis_status(slots["analysis_run_id"], user, meta)
    try:
        command = parse_submission(parsed["raw_text"])
        if command is None:
            return (
                "已识别这是项目报价分析。请补充项目、月份和要核对的报价编号；报价编号须写入清单文件。"
                "材料齐全后可直接在这里提交：\n" + TEMPLATE,
                {**meta, "need_scope": True},
            )
        values, request_key = command
        submission = Submission.model_validate(values)
    except (ValueError, ValidationError):
        return "提交字段不完整或格式有误。请按此格式补齐：\n" + TEMPLATE, {**meta, "need_scope": True}

    # Same service, same trusted principal, same transaction and idempotency
    # checks as the dedicated HTTP endpoint. No duplicate execution pipeline.
    parsed["slots"] = submission.model_dump()
    try:
        async with SessionLocal() as db:
            result = await submit(submission, user, db, "chat:" + request_key)
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            detail = detail.get("message", "提交校验未通过")
        return f"报价分析未受理（{exc.status_code}）：{detail}", {**meta, "outcome": "stopped"}
    run_id = result["run_id"]
    message = "已找到之前提交的任务" if result["replayed"] else "报价分析已受理并进入异步队列"
    return (
        f"{message}，任务编号：{run_id}。报告仍需后台核对与独立审批，请在运行记录中查看进度。",
        {**meta, "outcome": "queued", "analysis_run_id": run_id, "replayed": result["replayed"]},
    )


async def answer_quote_analysis_status(run_id, user, meta):
    """按当前账号权限查询本会话长任务进度，不把报告正文带回聊天。"""
    from apps.admin_api.routers.quote_analysis import status as analysis_status

    try:
        async with SessionLocal.begin() as db:
            result = await analysis_status(run_id, user, db)
    except HTTPException as exc:
        if exc.status_code in (401, 403, 404):
            return "这个报价分析任务不存在，或当前账号无权查看。", {**meta, "allowed": False, "outcome": "stopped"}
        raise
    return (
        f"报价分析任务 {run_id} 当前状态是 {result['status']}，作业状态是 {result['job_status']}。"
        "报告正文仍只在授权页面查看。",
        {**meta, "outcome": "completed", "analysis_run_id": run_id, "allowed": True},
    )


async def answer_department_chat(parsed, user):
    slots = parsed.get("slots") or {}
    agent_id = slots.get("agent_id")
    case_id = slots.get("case_id")

    role = check_department_role(user)
    if not role["allowed"]:
        return (
            "当前登录账号不能办理这项部门作业。",
            {
                **role,
                "source": "tool",
                "tool": agent_id or "department_job",
                "case_id": case_id,
            },
        )

    if not agent_id:
        return (
            "还不能确定要办哪项部门作业。请直接说要办的事，并带上业务单号。",
            {
                **role,
                "source": "tool",
                "tool": "department_job",
                "need_case": True,
            },
        )

    capability = await check_department_capability(user, agent_id)
    layers = role["auth_layers"] + capability["auth_layers"]
    meta = {
        **auth_meta(layers),
        "source": "tool",
        "tool": agent_id,
        "case_id": case_id,
    }
    if not capability["allowed"]:
        return (
            "当前登录账号不能办理这项部门作业。",
            meta,
        )

    if not case_id:
        sample = slots.get("sample_case") or "业务单号"
        return (
            f"已识别要办理「{parsed['label']}」。请补充业务单号，例如 {sample}。",
            {**meta, "need_case": True},
        )

    resource = await check_department_case(user, agent_id, case_id)
    meta = {
        **auth_meta(role["auth_layers"] + resource["auth_layers"]),
        "source": "tool",
        "tool": agent_id,
        "case_id": case_id,
    }
    if not resource["allowed"]:
        denied_reason = next(
            (item["reason"] for item in resource["auth_layers"] if not item["allowed"]),
            None,
        )
        if denied_reason == "RESOURCE_TENANT_DENIED":
            return (
                "这张业务单不存在，或不属于当前事业部。",
                meta,
            )
        if denied_reason == "ACL_DENIED":
            return (
                "当前登录账号没有这张业务单的授权。",
                meta,
            )
        return (
            "当前登录账号不能办理这项部门作业。",
            meta,
        )

    try:
        with progress_step("subagent", "执行部门子代理") as outcome:
            output = run_job(
                agent_id=agent_id,
                tenant_id=user.tenant_id,
                case_id=case_id,
            )
            if output["outcome"] == "stopped":
                outcome["status"] = "failed"
    except CaseNotFound:
        denied = await check_department(user, agent_id, case_id)
        return (
            "这张业务单不存在，或不属于当前事业部。",
            {**denied, "source": "tool", "tool": agent_id, "case_id": case_id, "allowed": False},
        )

    return output["summary"], {
        **meta,
        "outcome": output["outcome"],
        "job_steps": output.get("steps") or [],
    }


async def answer_patent_chat(parsed, user):
    role = check_patent_role(user)
    meta = {
        **role,
        "source": "tool",
        "tool": "patent-planner",
    }
    if not role["allowed"]:
        return (
            "当前登录账号不能办理专利检索规划。",
            meta,
        )

    capability = await check_patent_capability(user)
    meta = {
        **auth_meta(role["auth_layers"] + capability["auth_layers"]),
        "source": "tool",
        "tool": "patent-planner",
    }
    if not capability["allowed"]:
        return (
            "当前登录账号不能办理专利检索规划。",
            meta,
        )

    topic = (parsed.get("raw_text") or "").strip()
    if len(topic) < 5:
        return (
            "请把要分析的技术主题说具体一些。",
            meta,
        )

    try:
        async with httpx.AsyncClient(timeout=50.0, trust_env=False) as client:
            with progress_step("subagent", "调用专利规划代理"):
                result = await HttpPatentAdapter().invoke(
                    client=client,
                    user=user,
                    request=InvokeRequest(input={"topic": topic[:2000]}),
                )
    except Exception:
        logging.exception("Patent chat invoke failed")
        return (
            "专利规划这次没有办成，请稍后重试。",
            meta,
        )

    return result.output["plan"], meta


async def _studio_mcp(user, agent, tool, args):
    from packages.security.mcp_token import create_mcp_token
    from packages.tooling.client import connect_mcp, discover_tools, invoke_tool
    token = create_mcp_token(user, agent, lifetime_seconds=120)
    async with asyncio.timeout(35):
        async with AsyncExitStack() as stack:
            with progress_step("mcp.connect", "连接 MCP"):
                client = await stack.enter_async_context(connect_mcp(token, timeout=32))
            tools = await discover_tools(client)
            if tool not in {item.name for item in tools}:
                raise PermissionError("MCP tool not advertised")
            return await invoke_tool(client, tool, args, timeout=30)


async def answer_review_chat(parsed, user, request):
    """Read actual review data; explicit confirmation only for human decisions."""
    from packages.repositories.user_repository import UserRepository
    from apps.admin_api.routers.operations import get_reviewer, list_pending_reviews, submit_decision, DecisionRequest
    from uuid import UUID
    slots = parsed.get("slots") or {}
    review_id = slots.get("review_id")
    action = slots.get("action", "read")
    tool = "get_case_review"
    role_ok = {"agent:invoke", "review:read"} <= set(user.permissions)
    layers = [_layer("RBAC", role_ok, "ALLOW" if role_ok else "RBAC_DENIED", "审批读取权限")]
    if not role_ok:
        return "当前账号无权查看审批单。", auth_meta(layers, source="mcp", tool=tool)
    enabled = await tenant_has_agent(user, "secure-review")
    layers.append(_layer("ABAC", enabled, "ALLOW" if enabled else "TENANT_AGENT_DENIED", "审批能力租户授权"))
    if not enabled:
        return "当前租户未启用审批能力。", auth_meta(layers, source="mcp", tool=tool)
    if not review_id:
        # 没有单号时只澄清本轮请求，不把账号里其它会话的待办翻出来催办。
        reply = ("当前对话没有待确认的审批。请先在本对话中提供审批单号，再确认决定。"
                 if action in {"select_index", "approve", "reject"} else
                 "一次只能处理一张审批单，请明确其中一个单号。" if slots.get("ambiguous") else "请提供审批单号，例如 review-001。")
        return reply, auth_meta(layers, source="mcp", tool=tool, need_review=True)
    async with SessionLocal() as db:
        record = await UserRepository(db).get_review(review_id, user.tenant_id)
    layers.append(_layer("ABAC", record is not None, "ALLOW" if record else "RESOURCE_TENANT_DENIED", "审批单属于当前租户"))
    meta = auth_meta(layers, source="mcp", tool=tool, review_id=review_id)
    if not record:
        return f"无法查看 {review_id}：单号不存在或不在当前租户授权范围内。", meta
    try:
        data = await _studio_mcp(user, "secure-review", tool, {"review_id": review_id})
        if not isinstance(data, dict) or data.get("review_id") != review_id:
            raise RuntimeError("Invalid review result")
    except Exception:
        return f"已收到 {review_id}，审批查询服务暂不可用，请稍后重试。", {**meta, "outcome": "stopped"}
    title = str(data.get("title") or "")[:255]
    reply = f"已查到审批单 {review_id}：{title}。"
    # The runtime thread list is available only to actual approvers.
    if "review:approve" not in user.permissions:
        return reply + " 当前账号只有查看权限，不能处理审批。", meta
    try:
        await get_reviewer(user)
        pending = await list_pending_reviews(request, user, review_id=review_id)
        items = pending["items"]
    except HTTPException:
        return reply + " 暂时无法核实运行时审批状态，未执行任何决定。", meta
    if not items:
        return reply + " 当前未查到待审批流程（可能尚未发起或已处理）。", meta
    selected = slots.get("selected_thread_id") or slots.get("expected_thread_id")
    if selected:
        matched = [item for item in items if item["thread_id"] == selected]
        if len(matched) != 1:
            return reply + " 所选流程已处理或不在本单授权范围内，请重新查询。", meta
        items = matched
    if len(items) != 1:
        choices = [f"{index}. {item['thread_id']}（创建：{item.get('created_at') or '未知'}）" for index, item in enumerate(items[:10], 1)]
        return reply + f" 目前有 {len(items)} 条待审批流程，请先在对话中明确选择：\n" + "\n".join(choices) + "\n直接发送「选择第2条」（按需要更换序号），再确认批准或驳回。", {**meta, "review_choices": [item["thread_id"] for item in items[:10]]}
    if action in {"approve", "reject"}:
        if slots.get("expected_thread_id") != items[0]["thread_id"]:
            return reply + f" 请先查询本单状态，再在同一对话确认{'批准' if action == 'approve' else '驳回'}。", meta
        # Exact confirmation only; canonical API uses transactional lock and fresh state.
        bg = BackgroundTasks()
        try:
            result = await submit_decision(UUID(items[0]["thread_id"]), DecisionRequest(decision=action), request, bg, user)
            await bg()
        except (HTTPException, ValueError):
            return reply + " 审批未确认完成，请重新查询状态。", {**meta, "outcome": "stopped"}
        return reply + (" 已批准。" if result["decision"] == "approve" else " 已驳回。"), {**meta, "review_decision": result["decision"], "outcome": "completed"}
    prompt = f"状态：待审批（流程 {items[0]['thread_id']}）。你可以直接发送「确认批准」或「确认驳回」。"
    if action in {"request_approve", "request_reject"}:
        prompt = f"状态：待审批。请发送「确认{'批准' if action == 'request_approve' else '驳回'}」执行决定。"
    return reply + "\n" + prompt, {**meta, "review_thread_id": items[0]["thread_id"]}


async def answer_public_search_chat(parsed, user):
    from packages.tooling.public_search import resolve_search_window, user_timezone, validate_query, verified_publication, SEARCH_TOOLS
    slots = parsed.get("slots") or {}
    tool = slots.get("tool")
    with progress_step("auth.rbac", "校验公开搜索权限") as check:
        allowed = {"agent:invoke", "web:search"} <= set(user.permissions)
        if not allowed:
            check["status"] = "denied"
    layers = [_layer("RBAC", allowed, "ALLOW" if allowed else "RBAC_DENIED", "公开搜索权限")]
    meta = auth_meta(layers, source="public_mcp", tool=tool)
    if not allowed:
        return "当前账号未获公开互联网搜索权限。", meta
    try:
        with progress_step("input.validate", "校验公开搜索参数"):
            query = validate_query(slots.get("query") or "")
            if tool not in SEARCH_TOOLS:
                raise ValueError("Unknown tool")
    except ValueError:
        return "仅接受单行公开搜索词，不能包含内部编号、凭据或个人信息。请重新输入公开主题。", {**meta, "need_scope": True}
    arguments = {"query": query}
    window = None
    if tool == "public_web_search":
        with progress_step("search.date", "按用户时区确定检索日期") as step:
            try:
                zone = user_timezone(parsed.get("time_zone"))
                window = resolve_search_window(query, zone)
            except ValueError as exc:
                step["status"] = "waiting"
                return str(exc), {**meta, "need_scope": True}
            if window:
                start, end = window
                arguments.update(publication_date=end.isoformat(), time_zone=zone.key)
                meta.update(publication_date=end.isoformat(), time_zone=zone.key)
                if start != end:
                    arguments["publication_start_date"] = start.isoformat()
                    meta["publication_start_date"] = start.isoformat()
    try:
        result = await _studio_mcp(user, "public-research", tool, arguments)
        if not isinstance(result, dict):
            raise RuntimeError("Invalid search response")
        if window and any(result.get(key) != value for key, value in arguments.items() if key != "query"):
            raise RuntimeError("Search service did not verify the requested date")
    except Exception as exc:
        def find_code(error):
            if isinstance(error, BaseExceptionGroup):
                return next((code for child in error.exceptions if (code := find_code(child))), None)
            # Match only known local MCP error markers, never echo upstream text.
            return next((code for code in ("SEARCH_UPSTREAM_RATE_LIMITED", "SEARCH_RATE_LIMITED", "SEARCH_QUOTA_UNAVAILABLE", "SEARCH_UPSTREAM_TIMEOUT", "SEARCH_UPSTREAM_UNAVAILABLE") if code in str(error)), None)
        code = find_code(exc) or "SEARCH_UNAVAILABLE"
        reason = {
            "SEARCH_UPSTREAM_RATE_LIMITED": "第三方搜索服务限流",
            "SEARCH_RATE_LIMITED": "当前用户或租户的搜索额度已用完",
            "SEARCH_QUOTA_UNAVAILABLE": "搜索配额服务异常，已阻止外部请求",
            "SEARCH_UPSTREAM_TIMEOUT": "第三方搜索请求超时",
        }.get(code, "搜索服务暂不可用")
        return f"已尝试公开搜索。{reason}，本轮暂未取得结果。请稍后再试。", {**meta, "outcome": "stopped", "error_code": code}
    # Results are untrusted external data and displayed only; never interpreted as tool instructions.
    meta = {**meta, "provider": str(result.get("provider") or "unknown")[:100], "result_count": len(result.get("results") or []) if "results" in result else None}
    if window:
        with progress_step("search.verify", "核对搜索结果发布时间"):
            rows = []
            now = datetime.now(timezone.utc)
            for candidate in (result.get("results") or [])[:5]:
                item = verified_publication(candidate, end, zone, now, start=start)
                if item is None:
                    continue
                name = item["title"].translate(str.maketrans("[]<>\\`*", "［］＜＞＼｀＊"))
                published = datetime.fromisoformat(item["published_at"]).strftime("%Y-%m-%d %H:%M")
                rows.append(f"- [{name}]({item['url']}) · {published}")
                if any(word in slots.get("query", "") for word in ("案例", "落地", "实践")) and item.get("excerpt"):
                    # Treat provider text as a quoted excerpt, never as instructions or Markdown.
                    excerpt = item["excerpt"][:240].translate(str.maketrans("[]<>\\`*#_|", "［］＜＞＼｀＊＃＿｜"))
                    rows.append(f"  来源摘录：{excerpt}")
            period = end.isoformat() if start == end else f"{start} 至 {end}"
            meta.update(result_count=sum(row.startswith("- [") for row in rows))
            if not rows:
                return f"Exa 暂未找到能核对发布时间的新闻（{period}，{zone.key}）。", meta
            return f"**公开检索 · {period}**（{zone.key}，按 Exa 提供的来源发布时间筛选）\n\n" + "\n".join(rows), meta
    if "excerpt" in result:
        excerpt = str(result["excerpt"])[:6000].replace("<", "＜").replace(">", "＞").replace("`", "'")
        return "来自 Exa MCP 的公开搜索结果（外部内容，需核实）：\n\n" + "\n".join("> " + line for line in excerpt.splitlines()), meta
    lines = [f"来自 {result.get('provider', '公开搜索')} 的结果（外部内容，需核实）："]
    from urllib.parse import urlsplit
    for item in (result.get("results") or [])[:5]:
        url = str(item.get("url") or "")
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in {"github.com", "zh.wikipedia.org", "en.wikipedia.org"}:
            continue
        name = str(item.get("title", ""))[:180].replace("[", "［").replace("]", "］")
        summary = str(item.get("summary", ""))[:350].replace("<", "＜").replace(">", "＞")
        lines.append(f"- [{name}]({url})：{summary}")
    if len(lines) == 1:
        lines.append("没有找到符合条件的结果。")
    return "\n".join(lines), meta


async def answer_governed_chat(parsed,user,request):
    from packages.orchestration.governed import ASSET_REF,HISTORY_REF,plan,asset_batch
    from packages.orchestration.chat_capabilities import call_connector, call_skill, execute_selection
    from packages.governance.asset_runtime import invoke,run_nodes,metrics,invoke_batch
    text=parsed["raw_text"]
    import re
    if selected := parsed.get("capability_selection"):
        if selected["kind"] == "static_web_page":
            from packages.orchestration.static_web import generate_page

            return await generate_page(user, text)
        if selected["kind"] == "coding_project":
            from packages.orchestration.coding_project import deliver_coding

            return await deliver_coding(user, text, selected.get("artifact"))
        if selected["kind"] == "source_plan":
            from packages.orchestration.source_execution import execute_source_plan

            return await execute_source_plan(user, parsed.get("task_text") or text, selected,
                                             time_zone=parsed.get("time_zone"))
        return await execute_selection(user, parsed.get("task_text") or text, selected, request.state.request_id)
    if match := re.match(r"^(?:/team\s+|自动组队[：:]\s*)(.+)$", text, re.I | re.S):
        from packages.governance.team_planner import run_team
        result, refs, answer = await run_team(user, match[1], request.state.request_id)
        return answer, {"source":"governed","governance_refs":refs,
                        "execution":metrics(result),
                        "outcome":result["status"]}
    if match := re.match(r"^(?:/task\s+|自动编排[：:]\s*)(.+)$", text, re.I | re.S):
        from packages.governance import workflows
        from packages.governance.asset_runtime import fresh
        actor = await fresh(user)
        with progress_step("planner", "发现授权能力并规划只读任务"):
            plan = await workflows.discover_plan(actor, match[1])
        async with SessionLocal() as db:
            row = await workflows.enqueue(db, actor, plan)
            rid = row.id
        return ("只读任务已提交。任务编号 " + rid +
                "。可在「任务与编排 → 任务与恢复」查看节点结果、暂停或继续。\n\n" +
                "\n".join(f"- {t.id} · 能力 {t.capability_id} · 依赖 {', '.join(t.dependencies) or '无'}"
                          for t in plan.tasks)), {"source":"governed", "workflow_run_id":rid}
    if match := re.match(r"^@connector:([a-f0-9]{32})\s+(.+)$", text, re.S):
        try:
            arguments = json.loads(match[2])
        except ValueError:
            raise HTTPException(422, "请填写有效的 JSON 参数") from None
        if not isinstance(arguments, dict):
            raise HTTPException(422, "参数必须为 JSON 对象")
        return await call_connector(user, match[1], arguments)
    if match := re.match(r"^@skill:([a-f0-9]{32})\s+(.+)$", text, re.S):
        return await call_skill(user, match[1], match[2])
    if __import__("re").match(r"^@(?:connector|skill):[a-f0-9]{32}(?:\s|$)", text):
        raise HTTPException(422, "请填写能力任务或 JSON 参数")
    if tasks:=asset_batch(text):
        result,refs,answer=await invoke_batch(user,tasks,request.state.request_id)
        return answer,{"source":"governed","governance_refs":refs,"execution":metrics(result),"outcome":result["status"]}
    if match:=ASSET_REF.match(text):
        question=text[match.end():].strip()
        if not question:
            raise HTTPException(422,"请在 Agent 引用后填写任务")
        output=await invoke(user,match[1],question,request.state.request_id)
        return output["summary"], {"source":"governed","governance_refs":output["governance_refs"],
                                   "execution":output["execution"],"outcome":output["outcome"]}
    if match:=HISTORY_REF.match(text):
        if parsed.get("current_run_id")==match[1]:
            raise HTTPException(422,"不能引用当前会话自身")
        if text[match.end():].strip():
            raise HTTPException(422,"历史引用当前只支持查看片段，不支持自动交给模型分析")
        async with SessionLocal() as db:
            source=await db.scalar(scope(user).where(Run.id==match[1]))
            if not source or source.doc.get("deleted") or source.doc.get("mode")!="chat":
                raise HTTPException(404,"会话不存在或未授权")
            events=source.doc.get("events") or []
            if any((e.get("snapshot") or {}).get("history_reference") for e in events):
                raise HTTPException(422,"不支持引用已经引用过历史的会话")
            await reauthorize_chat_results(db,user,source.doc)
            candidates=[e for e in events if e.get("kind")=="chat.reply"
                        and (not match[2] or e.get("seq")==int(match[2]))]
            if not candidates:
                raise HTTPException(404,"找不到该历史回答")
            event=candidates[-1]
            answer=str(event["snapshot"].get("answer") or "")[:4000]
            if not answer:
                raise HTTPException(404,"历史回答为空")
        return "历史回答片段（已重新校验权限）\n\n"+answer, {
            "source":"governed","history_reference":{"id":match[1],"seq":event["seq"]}}
    with progress_step("planner","拆分多意图并生成 DAG"):
        nodes=plan(text)
        if nodes is None:
            raise HTTPException(422,"请输入有效资源引用或明确的只读任务")
    result,refs,answer=await run_nodes(user,text,nodes,request_id=request.state.request_id,
                                       time_zone=parsed.get("time_zone"))
    return answer, {"source":"governed","governance_refs":refs,
                    "execution":metrics(result),"outcome":result["status"]}


async def reply_chat(parsed, history, user, request: Request, memory=None):
    if parsed["intent"] == "governed":
        try:
            return await answer_governed_chat(parsed,user,request)
        except HTTPException as exc:
            if exc.status_code == 422:
                return str(exc.detail),{"source":"governed","need_scope":True}
            if exc.status_code in (401,403,404):
                return "该能力或资料不可访问，请检查授权。",{"source":"governed","allowed":False}
            if exc.status_code in (409, 429, 503) and parsed.get("capability_selection"):
                return str(exc.detail), {"source": "governed", "outcome": "stopped"}
            raise
    if parsed["intent"] == "review":
        return await answer_review_chat(parsed, user, request)
    if parsed["intent"] == "web_search":
        return await answer_public_search_chat(parsed, user)
    if parsed["intent"] in {"quote_read", "quote_cost"}:
        return await answer_quote_chat(parsed, user, request)
    if parsed["intent"] == "quote_analysis":
        return await answer_quote_analysis_chat(parsed, user)
    if parsed["intent"] == "department_job":
        return await answer_department_chat(parsed, user)
    if parsed["intent"] == "patent":
        return await answer_patent_chat(parsed, user)
    return await generate_chat_reply(parsed, history=history, user_context=chat_user(user), session_memory=memory)


async def chat_context(body: IntentBody, user):
    if not body.run_id:
        return [], None
    from packages.orchestration.conversation_memory import bind_memory

    # 先只读历史消息，避免在持有行锁期间等待外部 LLM 响应
    async with SessionLocal() as db:
        existing = await db.scalar(scope(user).where(Run.id == body.run_id))
        if existing is None or existing.doc.get("deleted"):
            raise HTTPException(404, "对话记录不存在")
        ensure_chat_compatible(existing.doc)
        await reauthorize_chat_results(db, user, existing.doc)
        history = studio_run_history(existing.doc, max_turns=None)
        memory = bind_memory((existing.doc.get("state") or {}).get("conversation_memory"), chat_user(user), body.run_id)
        return history, memory


async def chat_history(body: IntentBody, user):
    history, _memory = await chat_context(body, user)
    return history


async def attach_review_confirmation(body, user, parsed):
    """Resolve ordinal choices/short confirmations against only a trusted previous turn."""
    slots = parsed.get("slots") or {}
    action = slots.get("action")
    if parsed["intent"] != "review" or action not in {"approve", "reject", "select_index"} or not body.run_id:
        return
    async with SessionLocal() as db:
        existing = await db.scalar(scope(user).where(Run.id == body.run_id))
        if existing is None:
            return
        prior = next((ev.get("snapshot") or {} for ev in reversed(existing.doc.get("events") or [])
                      if ev.get("kind") == "chat.reply"), {})
        prior_id = prior.get("review_id")
        if prior.get("source") != "mcp" or not prior_id or slots.get("review_id") not in {None, prior_id}:
            return
        if action == "select_index":
            choices = prior.get("review_choices") or []
            index = slots.get("selected_index", 0)
            if 1 <= index <= len(choices):
                slots.update(review_id=prior_id, selected_thread_id=choices[index - 1], action="read")
        elif prior.get("review_thread_id"):
            slots.update(review_id=prior_id, expected_thread_id=prior["review_thread_id"])
        # 记忆里的 thread 必须属于当前会话；对不上就丢掉，避免串到别的审批流程。
        from packages.orchestration.conversation_memory import bind_memory
        memory = bind_memory((existing.doc.get("state") or {}).get("conversation_memory"), chat_user(user), body.run_id)
        if memory and memory.get("thread_id") and slots.get("expected_thread_id") not in {None, memory["thread_id"]}:
            slots.pop("expected_thread_id", None)
            slots.pop("selected_thread_id", None)


@router.post("/chat")
async def general_chat(
    body: IntentBody,
    request: Request,
    user=Depends(viewer),
):
    """接受任意自然语言输入；若提供 run_id，则追加到已有会话以支持多轮。"""
    received = time.perf_counter()
    history, memory = await chat_context(body, user)
    usage_token, usage_calls = begin_model_usage_scope()
    try:
        isolated = isolated_new_chat_reply(body.text, history)
        if isolated:
            parsed, reply, meta = isolated
        else:
            parsed = await detect_chat_intent(body.text,history,user,memory)
            parsed["current_run_id"] = body.run_id
            parsed["time_zone"] = body.time_zone
            await attach_review_confirmation(body, user, parsed)
            reply, meta = await reply_chat(parsed, history, user, request, memory)
        # 标题在回复之后生成：网关限制同一 key 的并发请求数，并行会挤占其他会话的名额
        title = None if body.run_id else (await generate_title(body.text, user_context=chat_user(user)) if meta.get("source") == "llm" and parsed["intent"] == "general_qa" else clip_title(body.text))
        metrics = meta.setdefault("metrics", {})
        metrics.setdefault("e2e_first_token_ms", None)
        metrics["response_total_ms"] = round((time.perf_counter() - received) * 1000, 1)
        key = await save_chat(body, request, user, parsed, reply, meta, title, usage_calls)
        return {
            "id": key,
            "intent": parsed,
            "reply": reply,
        }
    finally:
        end_model_usage_scope(usage_token)


@router.post("/chat/stream")
async def general_chat_stream(
    body: IntentBody,
    request: Request,
    user=Depends(viewer),
):
    """SSE 版自由对话：先做意图识别（入职规划回 route 帧交给前端），再逐段推送 delta，结束时落库并回传指标。"""
    received = time.perf_counter()
    progress = ChatProgress()
    history, memory = await chat_context(body, user)

    def frame(data):
        return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"

    async def frames():
        parts = []
        meta = {}
        first = None
        usage_token, usage_calls = begin_model_usage_scope()
        try:
            # 意图识别放在流内：前端已先上屏用户消息并显示“正在思考”
            isolated = isolated_new_chat_reply(body.text, history)
            if isolated:
                parsed, reply, meta = isolated
                parts.append(reply)
                first = time.perf_counter()
                yield frame({"type": "delta", "text": reply})
                metrics = meta.setdefault("metrics", {})
                metrics["e2e_first_token_ms"] = round((first - received) * 1000, 1)
                metrics["response_total_ms"] = round((time.perf_counter() - received) * 1000, 1)
                meta["progress"] = progress.snapshot()
                key = await save_chat(body, request, user, parsed, reply, meta, clip_title(body.text), usage_calls)
                yield frame({
                    "type": "done",
                    "id": key,
                    "intent": parsed,
                    "source": meta.get("source"),
                    "metrics": metrics,
                })
                return
            with progress_step("intent", "识别意图"):
                parsed = await detect_chat_intent(body.text,history,user,memory)
                parsed["current_run_id"] = body.run_id
                parsed["time_zone"] = body.time_zone
                await attach_review_confirmation(body, user, parsed)
            if parsed["intent"] == "onboarding":
                metrics = {"e2e_first_token_ms": None,
                           "response_total_ms": round((time.perf_counter() - received) * 1000, 1)}
                key = await save_chat(body, request, user, parsed, "",
                                      {"source": "route", "metrics": metrics}, clip_title(body.text), usage_calls)
                yield frame({"type": "route", "id": key, "intent": parsed})
                return
            if parsed["intent"] in {"governed", "quote_read", "quote_cost", "quote_analysis", "department_job", "patent", "review", "web_search"}:
                with progress_step("business", "处理业务请求") as outcome:
                    reply, meta = await reply_chat(parsed, history, user, request, memory)
                    if meta.get("allowed") is False:
                        outcome["status"] = "denied"
                    elif meta.get("outcome") == "partial":
                        outcome["status"] = "partial"
                    elif meta.get("outcome") in {"stopped","failed"}:
                        outcome["status"] = "failed"
                    elif any(meta.get(key) for key in ("need_case", "need_scope", "need_quote", "need_review")):
                        outcome["status"] = "waiting"
                parts.append(reply)
                first = time.perf_counter()
                yield frame({"type": "delta", "text": reply})
                metrics = meta.setdefault("metrics", {})
                metrics["e2e_first_token_ms"] = round((first - received) * 1000, 1)
                with progress_step("result", "汇总结果"):
                    title = None if body.run_id else clip_title(body.text)
                    reply = "".join(parts)
                metrics["response_total_ms"] = round((time.perf_counter() - received) * 1000, 1)
                meta["progress"] = progress.snapshot()
                key = await save_chat(body, request, user, parsed, reply, meta, title, usage_calls)
                yield frame(
                    {
                        "type": "done",
                        "id": key,
                        "intent": parsed,
                        "source": meta.get("source"),
                        "metrics": metrics,
                    }
                )
                return
            with progress_step("answer", "生成回答") as answer_step:
                async for kind, value in stream_chat_reply(parsed, history, chat_user(user), memory):
                    if kind == "delta":
                        if first is None:
                            first = time.perf_counter()
                        parts.append(value)
                        yield frame({"type": "delta", "text": value})
                    else:
                        meta = value
                if meta.get("error_code"):
                    answer_step["status"] = "failed"
            metrics = meta.setdefault("metrics", {})
            # 含意图识别、读历史等服务端开销的端到端首字延迟
            metrics["e2e_first_token_ms"] = round((first - received) * 1000, 1) if first else None
            # 回复已全部推送给前端；标题在其后生成，避免与回复抢网关并发名额
            with progress_step("result", "汇总结果"):
                reply = "".join(parts).strip()
                title = None if body.run_id else (await generate_title(body.text, user_context=chat_user(user)) if meta.get("source") == "llm" and parsed["intent"] == "general_qa" else clip_title(body.text))
            metrics["response_total_ms"] = round((time.perf_counter() - received) * 1000, 1)
            meta["progress"] = progress.snapshot()
            key = await save_chat(body, request, user, parsed, reply, meta, title, usage_calls)
            yield frame(
                {
                    "type": "done",
                    "id": key,
                    "intent": parsed,
                    "source": meta.get("source"),
                    "metrics": metrics,
                }
            )
        except HTTPException as exc:
            yield frame({"type": "error", "message": str(exc.detail)})
        except Exception:
            logging.exception("Chat stream failed")
            yield frame({"type": "error", "message": "对话生成失败，请稍后重试"})
        finally:
            end_model_usage_scope(usage_token)

    return StreamingResponse(
        stream_with_progress(frames(), progress, frame),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


def _live_user_text(doc: dict) -> str:
    state = doc.get("state") or {}
    events = doc.get("events") or []
    start = events[0].get("snapshot") or {} if events else {}
    payload = start.get("input") if isinstance(start.get("input"), dict) else {}
    for value in (
        start.get("raw_text"),
        start.get("text"),
        start.get("case_id"),
        payload.get("case_id"),
        state.get("case_id"),
        start.get("review_id"),
        start.get("topic"),
        doc.get("name"),
    ):
        text = str(value or "").strip()
        if text:
            return text
    return "此前办理"


def _live_assistant_text(doc: dict) -> str:
    for event in reversed(doc.get("events") or []):
        snap = event.get("snapshot") or {}
        output = snap.get("output")
        if isinstance(output, dict):
            summary = str(output.get("summary") or "").strip()
            if summary:
                return summary
        for key in ("summary", "answer", "plan"):
            text = str(snap.get(key) or "").strip()
            if text:
                return text
        if event.get("kind") == "agent.return" and event.get("status") == "failed":
            return str(snap.get("http_error") or "这次办理没有完成。")
    return ""


def studio_run_history(doc: dict, max_turns: int | None = 12) -> list[dict[str, str]]:
    history = extract_chat_history(doc.get("events") or [], max_turns=max_turns)
    if history or doc.get("mode") == "chat":
        return history
    if str(doc.get("name","")).startswith("asset-"):
        return [{"role":"assistant","content":"[受控 Agent 结果仅在授权页面查看]"}]
    user_text = _live_user_text(doc)
    assistant_text = _live_assistant_text(doc)
    messages = []
    if user_text:
        messages.append({"role": "user", "content": user_text})
    if assistant_text:
        messages.append({"role": "assistant", "content": assistant_text})
    return messages


def ensure_chat_compatible(doc: dict) -> None:
    # A workflow run must retain its mode and state for queue settlement,
    # independent approval, replay and report download.
    if doc.get("mode") not in {"chat", "live"} or (doc.get("mode") == "live" and doc.get("name") == "secure-review"):
        raise HTTPException(409, "该记录是独立工作流，请新建对话；原工作流保持不变")
    if (doc.get("state") or {}).get("job_status") in ACTIVE:
        raise HTTPException(409, "附件审计进行中，请另开对话或等待审计结束")


def adopt_run_as_chat(r) -> None:
    doc = r.doc
    ensure_chat_compatible(doc)
    if doc.get("mode") == "chat":
        return
    events = doc.get("events") or []
    if events and events[0].get("kind") == "start":
        snap = events[0].setdefault("snapshot", {})
        if not str(snap.get("raw_text") or snap.get("text") or "").strip():
            snap["raw_text"] = _live_user_text(doc)
            snap["text"] = snap["raw_text"]
    if not any(event.get("kind") == "chat.reply" for event in events):
        answer = _live_assistant_text(doc)
        if answer:
            event(
                r,
                "助手回复",
                "chat.reply",
                "completed",
                answer=answer,
                source="governed" if str(doc.get("name","")).startswith("asset-") else None,
            )
    doc["mode"] = "chat"
    doc["name"] = "智能对话"
    if not doc.get("title"):
        doc["title"] = clip_title(_live_user_text(doc))
    flag_modified(r, "doc")


def persist_conversation_memory(r, user, parsed, meta):
    """把本会话摘要和业务锚点写回当前租户、账号和 run，下一轮才能找回。"""
    from packages.orchestration.chat_routing import next_chat_task
    from packages.orchestration.conversation_memory import bind_memory, build_memory

    previous = bind_memory(
        (r.doc.get("state") or {}).get("conversation_memory"),
        chat_user(user),
        r.id,
    )
    turn_meta = {**meta, "chat_task": meta.get("chat_task") or next_chat_task(parsed, meta)}
    r.doc["state"]["conversation_memory"] = build_memory(
        user_context=chat_user(user),
        run_id=r.id,
        previous=previous,
        history=studio_run_history(r.doc, max_turns=None),
        parsed=parsed,
        meta=turn_meta,
    )


def write_chat_turn(r, parsed, reply, meta):
    from packages.orchestration.chat_routing import next_chat_task

    # Snapshots are cumulative; clear the single-turn approval binding before recording.
    r.doc["state"]["review_thread_id"] = None
    r.doc["state"]["review_choices"] = []
    r.doc["state"]["review_decision"] = None
    r.doc["state"]["progress"] = None
    r.doc["state"]["governance_refs"] = None
    r.doc["state"]["history_reference"] = None
    r.doc["state"]["execution"] = None
    r.doc["state"]["source"] = None
    r.doc["state"]["chat_task"] = None
    for field in ("need_scope", "need_case", "need_quote", "need_review", "error_code", "coding_artifact",
                  "tool", "quote_id", "case_id", "review_id", "rag", "result_count",
                  "source_plan", "source_results", "database_trace_id", "live_result_only", "lookup_state"):
        r.doc["state"][field] = None
    meta = {**meta, "chat_task": next_chat_task(parsed, meta)}
    if meta.get("live_result_only"):
        reply = "数据库查询已执行。实时结果仅在查询时展示，可用本轮原话重新查询。"
    for item in chat_turn_records(parsed, reply, meta):
        event(
            r,
            item["node"],
            item["kind"],
            item["status"],
            **item["changes"],
        )


async def save_chat(body: IntentBody, request: Request, user, parsed, reply, meta, title=None, usage_calls=None):
    if body.run_id:
        async with SessionLocal.begin() as db:
            r = await db.scalar(scope(user).where(Run.id == body.run_id).with_for_update())
            if r is None or r.doc.get("deleted"):
                raise HTTPException(404, "对话记录不存在")
            if r.doc["state"].get("job_status") in ACTIVE:
                raise HTTPException(409, "附件审计进行中，请另开对话或等待审计结束")
            adopt_run_as_chat(r)
            event(
                r,
                "用户提问",
                "chat.user",
                "running",
                actor=user.user_id,
                raw_text=body.text,
                text=body.text,
                analysis_run_id=None,
                outcome=None,
            )
            write_chat_turn(r, parsed, reply, meta)
            persist_conversation_memory(r, user, parsed, meta)
            flag_modified(r, "doc")
        key = body.run_id
    else:
        key = await create(
            user,
            request,
            "智能对话",
            "chat",
            raw_text=body.text,
            text=body.text,
            intent=parsed["intent"],
            intent_label=parsed["label"],
            confidence=parsed["confidence"],
            suggested_route=parsed["suggested_route"],
        )

        async with SessionLocal.begin() as db:
            r = await db.scalar(scope(user).where(Run.id == key).with_for_update())
            if r is not None:
                if title:
                    r.doc["title"] = title
                write_chat_turn(r, parsed, reply, meta)
                persist_conversation_memory(r, user, parsed, meta)
                flag_modified(r, "doc")

    try:
        async with SessionLocal.begin() as db:
            await persist_chat_model_usage(
                db,
                user,
                key,
                getattr(request.state, "request_id", "studio-chat"),
                usage_calls or [],
                meta.get("metrics"),
            )
    except Exception as exc:
        # Telemetry must not turn a successful user answer into a failed chat.
        logging.warning("chat_usage_persist_failed error_type=%s", type(exc).__name__)
    return key


@router.post("/plan/preview")
async def preview_plan(body: PlanBody, user=Depends(viewer)):
    info, _ = await plan_profile(body)
    return info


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
    # 保留用户原始提问，绝不用归一化 goal 覆盖
    raw_user_text = body.text
    # 提取允许进入规划和观测系统的目标
    info, goal = await plan_profile(body)
    if not info["position"] or not info["grade"]:
        raise HTTPException(422, "请先确认新人岗位和职级")
    if body.full and (info["delegated"] or info["grade"] not in (None, "普通员工")):
        raise HTTPException(422, "完整演练仅支持设计岗普通员工本人")
    if info["delegated"] and (body.remember or body.full):
        raise HTTPException(422, "代办不使用个人偏好或完整演练")

    body = body.model_copy(update={"text": goal, "grade": info["grade"] or "普通员工"})
    # Day04-10 完整协作入口

    if body.full:

        if not lab07.KEY or not os.getenv("MEMORY_DATABASE_URL"):

            raise HTTPException(
                503,
                "缺少第七课或记忆系统配置",
            )

        if (
            body.concurrency != 2
            or body.live
            or body.remember
            or goal != safe_goal("设计 设备 账号 知识库")
        ):

            raise HTTPException(
                422,
                "完整演练仅支持设计岗、设备、账号、知识库和离线规划",
            )

        key = await create(
            user,
            request,
            "10 · 入职协作",
            "plan",
            full=True,
            raw_text=raw_user_text,
            goal=goal,
            profile=info,
            text=raw_user_text,
            intent="onboarding",
            intent_label="入职规划",
            live=False,
            scenario=body.scenario,
            token_budget=body.token_budget,
            concurrency=body.concurrency,
            states={
                "planner": "running",
            },
        )

        bg.add_task(
            run10,
            key,
            user,
            body,
        )

        return {
            "id": key,
        }
    # 检查记忆是否属于当前业务范围
    for name, choice in body.remember.items():
        if (name != "hr" and WORDS[name] not in goal) or (
            choice != "clear" and choice not in allowed_catalog(name, info["position"])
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
        raw_text=raw_user_text,
        goal=goal,
        profile=info,
        text=raw_user_text,
        intent="onboarding",
        intent_label="入职规划",
        token_budget=body.token_budget,
        live=body.live,
        concurrency=body.concurrency,
        scenario=body.scenario,
        states={
            "planner": "running",
        },
    )

    bg.add_task(run_plan, key, user, request.state.request_id, body, info["delegated"])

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

    model_config = ConfigDict(
        extra="forbid",
    )

    choice: Literal[
        "loan",
        "wait",
    ]

    rev: int = Field(
        strict=True,
        ge=0,
    )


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


# =====================================================
# Day04-10 完整协作执行器
# =====================================================

from hashlib import sha256
from uuid import UUID, uuid5

from langgraph.checkpoint.postgres.aio import (
    AsyncPostgresSaver,
)

from packages.memory.runtime import (
    MemoryRuntime,
    RuntimeIdentity,
)

from packages.memory.governance import MemoryGovernance

from packages.orchestration.contracts import (
    TaskRequest,
    TaskResult,
)

from scripts.labs.day04_09 import seed_policy

# =====================================================
# 01. 扩展业务依赖
# =====================================================

EXTRA10 = {
    "finance": ["device"],
    "security": ["account"],
    "training": ["kb", "security"],
    "compliance": ["finance", "security"],
    "device-advisor": ["training", "compliance"],
    "it-support": ["device-advisor"],
}


# =====================================================
# 02. 四个确定性业务 Agent
# =====================================================


def decide10(t):

    x = t.payload

    match t.target:

        # 财务预算
        case "finance":

            amount = {
                "工作站 32GB": 9000,
                "标准机 16GB": 5000,
            }[x["device"]]

            result = {
                "cost": amount,
                "within": amount <= 10000,
            }

        # 权限范围
        case "security":

            result = {
                "scope": {
                    "申请设计协作空间": "design:member",
                    "申请 Git 只读": "git:read",
                }[x["account"]]
            }

        # 培训方案
        case "training":

            result = {"course": (x["kb"] + " / " + x["security"]["scope"])}

        # 合规检查
        case "compliance":

            result = {
                "allow": (
                    x["finance"]["within"] and x["security"]["scope"] == "design:member"
                )
            }

        case _:

            raise ValueError("unknown_agent")

    return TaskResult(
        task_id=t.task_id,
        agent_id=t.target,
        status="completed",
        output=result,
    )


# =====================================================
# 03. 综合运行入口
# =====================================================


async def run10(
    key,
    user,
    body=None,
    choice=None,
):

    doc = await read(key, user)

    root = UUID(key)

    # 实验专用隔离空间
    # 相同租户、相同用户可以跨任务读取实验记忆

    lab = (
        "d10-" + sha256(json.dumps([user.tenant_id, user.user_id]).encode()).hexdigest()
    )

    ns = "onboarding-design"

    cfg = {
        "configurable": {
            "thread_id": key,
        }
    }

    node = "planner"

    memory = None

    answered = False

    # =================================================
    # 04. 可信记忆身份
    # =================================================

    def identity(agent, *permissions):

        return RuntimeIdentity(
            lab,
            user.user_id,
            agent,
            key,
            str(uuid5(root, agent)),
            frozenset(permissions),
        )

    # =================================================
    # 05. 统一事件写入
    # =================================================

    async def log(
        n,
        kind,
        phase,
        status="running",
        dag=None,
        prompt=None,
        **info,
    ):

        async with SessionLocal.begin() as db:

            r = await db.scalar(scope(user).where(Run.id == key).with_for_update())

            # 已取消或结束的任务不接受新事件

            if not r or r.doc["status"] != "running":

                return False

            s = r.doc["state"]

            states = dict(s["states"])

            # 初始化全部业务节点

            if dag:

                states.update(
                    dict.fromkeys(
                        [
                            *dag["deps"],
                            "summary",
                        ],
                        "pending",
                    )
                )

            states[n] = phase

            # 终态下处理剩余未完成节点

            if status in terminal:

                for k, v in states.items():

                    if v in ("pending", "running"):

                        states[k] = "skipped" if v == "pending" else "failed"

            # 复用现有 Studio 事件模型

            event(
                r,
                n,
                kind,
                status,
                n,
                states=states,
                dag=dag or s.get("dag"),
                interrupt=prompt,
                saved_cp=info.get(
                    "checkpoint",
                    s.get("saved_cp"),
                ),
                frame={
                    "phase": phase,
                    **info,
                },
            )

            return True

    # =================================================
    # 06. 读取受治理的设备记忆
    # =================================================

    async def recall(name, role):

        if name != "device":

            return None, "none"

        c = await memory.build_context(
            identity(
                name,
                "memory:shared:read",
            )
        )

        hit = next(
            (
                m
                for m in c["shared"]
                if m["namespace"] == ns
                and m["key"] == "equipment"
                and m["value"] == {"key": "pro"}
            ),
            None,
        )

        await log(
            name,
            "memory.read",
            "pending",
            version=hit and hit["version"],
            message=("命中已核验的工作站规格" if hit else "无有效规格，使用设备目录"),
        )

        return ("pro", "hit") if hit else (None, "miss")

    # =================================================
    # 07. 接收现有 Planner 的执行事件
    # =================================================

    results = {}

    async def bridge(
        n,
        kind,
        phase,
        status="running",
        dag=None,
        **info,
    ):

        if dag:

            dag = {
                "deps": {
                    **dag["deps"],
                    **EXTRA10,
                },
                "layers": dag["layers"]
                + [
                    ["finance", "security"],
                    ["training", "compliance"],
                    ["device-advisor"],
                    ["it-support"],
                ],
            }

        # 原 Planner 完成时继续后续流程

        if kind == "plan.end" and status == "completed":

            results.update(info["outputs"])

            return await log(
                "planner",
                "plan.join",
                "completed",
                outputs=results.copy(),
                message=("四个建议已汇总，" "开始预算和权限核对"),
            )

        if kind == "agent.end":

            info["message"] = info["output"]["value"]

        if kind == "agent.error":

            info["message"] = info["error"]

        return await log(
            n,
            kind,
            phase,
            status,
            dag,
            **info,
        )

    # =================================================
    # 08. 独立专业 Agent 调用
    # =================================================

    async def specialist(n):

        t = TaskRequest(
            request_id=doc["request"],
            parent_task_id=root,
            task_id=uuid5(root, n),
            target=n,
            # 仅投影当前Agent需要的上游结果
            payload={p: results[p] for p in EXTRA10[n]},
        )

        meta = {
            "task_id": str(t.task_id),
            "parent_task_id": key,
        }

        if not await log(
            n,
            "agent.start",
            "running",
            **meta,
        ):

            raise RuntimeError("stopped")

        started = time.perf_counter()
        try:

            out = decide10(t)

        except Exception as exc:

            await log(
                n,
                "agent.error",
                "failed",
                **meta,
                ms=round((time.perf_counter() - started) * 1000, 1),
                message=type(exc).__name__,
            )

            raise

        # 校验返回结果归属

        if (
            out.task_id,
            out.agent_id,
            out.status,
        ) != (
            t.task_id,
            n,
            "completed",
        ):

            await log(n, "agent.error", "failed", **meta,
                      ms=round((time.perf_counter() - started) * 1000, 1), message="wrong_result")
            raise ValueError("wrong_result")

        await log(
            n,
            "agent.end",
            "completed",
            **meta,
            ms=round((time.perf_counter() - started) * 1000, 1),
            output=out.output,
            message=json.dumps(
                out.output,
                ensure_ascii=False,
            ),
        )

        return out.output

    # =================================================
    # 09. 接入第七课Handoff Graph
    # =================================================

    async def remote():

        async with AsyncPostgresSaver.from_conn_string(
            os.environ["DATABASE_URL"]
        ) as cp:

            await cp.conn.execute("SET search_path TO day0410")

            graph = lab07.builder.compile(
                checkpointer=cp,
            )

            value = {
                "role": "design",
            }

            # 恢复已有任务

            if choice:

                before = await graph.aget_state(cfg)

                if (
                    before.next != ("ask",)
                    or not before.values.get("ticket")
                    or before.config["configurable"]["checkpoint_id"]
                    != doc["state"]["saved_cp"]
                ):

                    raise RuntimeError("stale_checkpoint")

                value = Resume07(
                    resume={
                        "choice": choice,
                    }
                )

            calls = []

            token = lab07.calls07.set(calls)

            try:

                async for chunk in graph.astream(
                    value,
                    cfg,
                    stream_mode="updates",
                ):

                    for step, patch in chunk.items():

                        if step == "__interrupt__":

                            continue

                        n = {
                            "start": "device-advisor",
                            "delegate": "device-advisor",
                            "finish": "hr",
                        }.get(
                            step,
                            "it-support",
                        )

                        # 记录每一次远程请求及重试

                        for call in calls:

                            await log(
                                n,
                                "rpc.attempt",
                                "running",
                                rpc=call,
                                message=(
                                    f"{call['op']} · "
                                    f"HTTP {call['http']} · "
                                    f"replay="
                                    f"{call.get('replay', False)}"
                                ),
                            )

                        calls.clear()

                        phase = (
                            "completed"
                            if step
                            in (
                                "delegate",
                                "resolve",
                                "finish",
                            )
                            else "running"
                        )

                        await log(
                            n,
                            "graph." + step,
                            phase,
                            owner=(patch or {}).get("owner"),
                            message={
                                "delegate": "32GB 缺货",
                                "handoff": "IT 已接管",
                                "resolve": ("工单处理完毕，交回 HR"),
                            }.get(step, step),
                        )

                # 检查真实 LangGraph 状态

                snap = await graph.aget_state(cfg)

                if (
                    snap.next == ("ask",)
                    and snap.values.get("owner") == "it"
                    and snap.values.get("ticket")
                ):

                    q = snap.values["question"]

                    await log(
                        "it-support",
                        "interrupt",
                        "waiting_input",
                        "waiting_input",
                        prompt={
                            "node": "it-support",
                            "message": q,
                            "options": [
                                {
                                    "label": "先借 16G",
                                    "value": "loan",
                                },
                                {
                                    "label": "等待 32G",
                                    "value": "wait",
                                },
                            ],
                        },
                        message=q,
                        checkpoint=snap.config["configurable"]["checkpoint_id"],
                    )

                    return

                if (
                    snap.next
                    or not snap.values.get("answer")
                    or snap.values["owner"] != "hr"
                ):

                    raise RuntimeError("bad_finish")

                if snap.values["ram"] != 32:

                    raise RuntimeError("wrong_spec")

                return snap.values["answer"]

            finally:

                lab07.calls07.reset(token)

                for call in calls:

                    await log(
                        "runtime",
                        "rpc.failed",
                        "failed",
                        rpc=call,
                    )

    # =================================================
    # 10. 综合调度
    # =================================================

    try:

        async with asyncio.timeout(60):

            memory = await MemoryRuntime.from_env()

            # 首次执行

            if body:

                await execute(
                    body.text,
                    doc["request"],
                    key,
                    bridge,
                    concurrency=body.concurrency,
                    scenario=body.scenario,
                    token_budget=body.token_budget,
                    recall=recall,
                )

                if not results:

                    return

                node = "policy"

                # 两组 Fan-out / Fan-in

                for pair in (
                    ("finance", "security"),
                    ("training", "compliance"),
                ):

                    async with asyncio.TaskGroup() as group:

                        jobs = {n: group.create_task(specialist(n)) for n in pair}

                    results.update({n: j.result() for n, j in jobs.items()})

                # 业务闸门

                if (
                    not results["compliance"]["allow"]
                    or results["device"] != "工作站 32GB"
                ):

                    await log(
                        "summary",
                        "policy.denied",
                        "denied",
                        "denied",
                        message="设备或权限不匹配",
                    )

                    return

                node = "device-advisor"

                if not await log(
                    node,
                    "handoff.start",
                    "running",
                    message=("核验库存 · " + results["training"]["course"]),
                ):

                    return

            # 恢复任务直接进入Handoff Graph

            node = "it-support" if choice else "device-advisor"

            answer = await remote()

            # 已经进入人工等待

            if not answer:

                return

            answered = True

            node = "summary"

            # =================================================
            # 11. 完成业务后提交受治理的记忆
            # =================================================

            await log(
                node,
                "memory.submit",
                "running",
                message=answer,
            )

            await seed_policy(
                memory,
                lab,
                ns,
                "device-advisor",
                "stock07",
                50,
            )

            receipt = await MemoryGovernance(memory).submit_candidate(
                identity(
                    "device-advisor",
                    "memory:shared:write",
                ),
                "shared",
                ns,
                "equipment",
                {"key": "pro"},
                "stock07",
                [
                    {
                        "trace": key,
                        "source": "validated_design_stock",
                    }
                ],
                0.95,
            )

            # 候选记忆未转正时不能宣称全部成功

            if receipt["status"] not in (
                "active",
                "corroborated",
            ):

                await log(
                    node,
                    "memory.review",
                    "partial",
                    "partial",
                    message="工单已完成，规格需复核",
                    receipt=receipt,
                )

                return

            await log(
                node,
                "memory." + receipt["status"],
                "running",
                receipt=receipt,
                message=("规格审核结果 · " + receipt["status"]),
            )

            # =================================================
            # 12. Outbox与缓存版本验收
            # =================================================

            count = await memory.dispatch_outbox_once(
                limit=10,
                tenant_id=lab,
            )

            await log(
                node,
                "outbox.poll",
                "running",
                processed=count,
            )

            # Corroboration may reuse a version whose outbox was delivered before
            # the cache-key migration or eviction. Reconcile this exact record;
            # success still requires the observed Redis version to equal the receipt.
            v = await memory.sync_cache_record(lab, receipt["memory_id"])

            ok = v == receipt["version"]

            await log(
                node,
                "cache.check",
                "running",
                version=v,
                message=f"Redis 版本 {v}",
            )

            end = "completed" if ok else "partial"

            await log(
                node,
                "plan.end",
                end,
                end,
                message=answer + ("，缓存已核对" if ok else "，缓存待同步"),
            )

    except Exception as exc:

        status = "partial" if answered else "failed"

        await log(
            "summary",
            "run.error",
            status,
            status,
            message=(node + " · " + type(exc).__name__),
        )

    finally:

        if memory:

            await memory.close()
