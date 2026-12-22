"""Day03/07. 在项目根目录以 -m 运行。"""

import argparse
import asyncio
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from time import time_ns
from typing import Annotated, TypedDict
from uuid import NAMESPACE_URL, uuid4, uuid5

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.runtime import Runtime
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command, Overwrite, interrupt


class State(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    last_archived_message_id: str
    next_archive_sequence: int
    last_quote: str


@dataclass
class Ctx:
    ns: tuple
    thread: str
    lookup: object
    memory: "Memory"
    limit: int
    view: dict = field(default_factory=dict)


def msg(cls, text, kind="user"):
    return cls(
        text,
        id=uuid4().hex,
        additional_kwargs={"type": kind, "created_at": time_ns() // 1_000_000},
    )


def stable(*parts):
    return str(uuid5(NAMESPACE_URL, json.dumps(parts, ensure_ascii=False)))


def facts(text):
    if m := re.fullmatch(r"星河科技预算上限(?:改为)?([0-9]+)万元", text):
        yield "scenarios", "xinghe", int(m[1])
    if text in ("以后金额用万元", "以后金额用元"):
        yield "user", "unit", text.removeprefix("以后金额用")
    if text == "离线部署因缺镜像失败，补齐后通过":
        yield "experience", "offline", "离线部署前核对镜像和依赖清单"


class Memory:
    def __init__(self):
        self.db = InMemoryStore()
        self.tail = {}

    async def drain(self, ns):
        if task := self.tail.get(ns):
            await task

    async def refresh(self, c, text):
        await self.drain(c.ns)
        c.view.clear()
        keys = [("user", "unit")]
        if "星河" in text:
            keys.append(("scenarios", "xinghe"))
        if "离线" in text:
            keys.append(("experience", "offline"))
        for layer, key in keys:
            item = await self.db.aget((*c.ns, layer), key)
            if item:
                c.view[key] = item.value["value"]
        print("read", sorted(c.view))

    async def before(self, state: State, runtime: Runtime[Ctx]):
        await self.refresh(runtime.context, state["messages"][-1].content)
        return {}

    def enqueue(self, ns, batch):
        prev = self.tail.get(ns)

        async def extract():
            if prev:
                await prev
            for rid, row in batch:
                if row["role"] != "user" or row["kind"] != "user":
                    continue
                for layer, key, value in facts(row["message"]["content"]):
                    await self.db.aput(
                        (*ns, layer), key, {"value": value, "source": rid}
                    )
                    print("extract", layer, key)

        self.tail[ns] = asyncio.create_task(extract())
        return self.tail[ns]

    async def after(self, state: State, runtime: Runtime[Ctx]):
        c = runtime.context
        history = state["messages"]
        cursor = state.get("last_archived_message_id")
        start = [m.id for m in history].index(cursor) + 1 if cursor else 0
        seq = state.get("next_archive_sequence", 0)
        batch = []
        for m in history[start:]:
            kind = m.additional_kwargs.get("type", "user")
            if isinstance(m, SystemMessage) or kind in {
                "history_placeholder",
                "memory",
            }:
                continue
            if not m.id:
                raise ValueError("缺少源消息 ID")
            rid = stable(*c.ns, c.thread, "main", m.id)
            role = {"human": "user", "ai": "assistant", "tool": "tool"}[m.type]
            row = {
                "sequence": seq,
                "thread_id": c.thread,
                "role": role,
                "kind": kind,
                "message": m.model_dump(mode="json"),
            }
            raw = (*c.ns, "raw")
            old = await self.db.aget(raw, rid)
            if old and old.value != row:
                raise ValueError("归档 ID 冲突")
            if not old:
                await self.db.aput(raw, rid, row)
            batch.append((rid, row))
            seq += 1
        if not batch:
            return {}
        job = self.enqueue(c.ns, batch)
        update = {
            "last_archived_message_id": batch[-1][1]["message"]["id"],
            "next_archive_sequence": seq,
        }
        trim = bool(cursor) and count_tokens_approximately(history) >= c.limit
        if trim:
            await job
            mark = msg(HumanMessage, "更早轮次请查归档", "history_placeholder")
            system = [m for m in history[:start] if isinstance(m, SystemMessage)]
            update["messages"] = Overwrite([*system, mark, *history[start:]])
        print("archive", len(batch), "next", seq, "trim", trim)
        return update


async def business(state: State, runtime: Runtime[Ctx]):
    c = runtime.context
    text = state["messages"][-1].content
    view = c.view
    if text == "星河预算呢":
        answer = f"{view['xinghe']}万元" if "xinghe" in view else "未记录"
    elif text == "离线部署注意什么":
        answer = view.get("offline", "未记录")
    elif list(facts(text)):
        answer = "收到，按本轮信息更新。"
    elif text in ("查报价", "再查那张") or re.fullmatch(r"查quote-[0-9]{3}", text):
        q = text[1:] if text.startswith("查quote-") else ""
        if text == "再查那张":
            q = state.get("last_quote", "")
        extra = []
        while not re.fullmatch(r"quote-[0-9]{3}", q):
            q = interrupt(
                {"field": "quote_id", "question": "请输入 quote-001 这类编号"}
            )
            q = q.strip() if isinstance(q, str) else ""
            if re.fullmatch(r"quote-[0-9]{3}", q):
                extra.append(msg(HumanMessage, q))
        if extra:
            await c.memory.refresh(c, text)
        call_id = uuid4().hex
        call = msg(AIMessage, "").model_copy(
            update={
                "tool_calls": [
                    {
                        "id": call_id,
                        "name": "get_quote",
                        "args": {"quote_id": q},
                        "type": "tool_call",
                    }
                ]
            }
        )
        data = await c.lookup(q)
        if data["id"] != q or type(data["price_cents"]) is not int:
            raise ValueError("报价结果不匹配")
        unit = view.get("unit", "元")
        amount = Decimal(data["price_cents"]) / (1000000 if unit == "万元" else 100)
        answer = f"{q} {amount:,.6f}万元" if unit == "万元" else f"{q} {amount:,.2f}元"
        safe = {"id": q, "price_cents": data["price_cents"]}
        tool = ToolMessage(
            content=json.dumps(safe),
            tool_call_id=call_id,
            id=uuid4().hex,
            additional_kwargs={"created_at": time_ns() // 1_000_000},
        )
        return {
            "last_quote": q,
            "messages": [*extra, call, tool, msg(AIMessage, answer)],
        }
    else:
        answer = "本轮不写入长期偏好。"
    return {"messages": [msg(AIMessage, answer)]}


def build(mem):
    g = StateGraph(State, context_schema=Ctx)
    g.add_node("recall", mem.before)
    g.add_node("business", business)
    g.add_node("archive", mem.after)
    g.add_edge(START, "recall")
    g.add_edge("recall", "business")
    g.add_edge("business", "archive")
    g.add_edge("archive", END)
    return g.compile(checkpointer=InMemorySaver(), store=mem.db)


async def demo(owner, lookup, live):
    mem = Memory()
    graph = build(mem)
    ns = (*owner, "customer-service")

    async def turn(chat, text, who=ns, limit=30000):
        tid = stable(*who, chat)
        cfg = {
            "configurable": {"thread_id": tid},
            "run_name": "day03_07",
            "metadata": {"thread_id": tid},
        }
        c = Ctx(who, tid, lookup, mem, limit)
        payload = (
            text
            if isinstance(text, Command)
            else {"messages": [msg(HumanMessage, text)]}
        )
        out = await graph.ainvoke(payload, config=cfg, context=c)
        if out.get("__interrupt__"):
            print(chat, "等待编号")
            return None
        print(chat, out["messages"][-1].content)
        return out

    await turn("A", "以后金额用万元")
    await turn("A", "星河科技预算上限36万元")
    x = await turn("A", "星河科技预算上限改为42万元", limit=1)
    assert len(x["messages"]) == 3 and x["next_archive_sequence"] == 6
    assert (await turn("B", "星河预算呢"))["messages"][-1].content == "42万元"
    await turn("B", "离线部署因缺镜像失败，补齐后通过")
    assert "镜像" in (await turn("C", "离线部署注意什么"))["messages"][-1].content
    if not live:
        for other in (("深圳", "乙", ns[2]), ("上海", "甲", ns[2])):
            assert (await turn("B", "星河预算呢", other))["messages"][
                -1
            ].content == "未记录"
    await turn("A", "仅本次汇报简洁点")
    x = await turn("A", "查quote-001", limit=1)
    assert len(x["messages"]) == 5 and x["next_archive_sequence"] == 12
    assert x["messages"][-3].tool_calls[0]["id"] == x["messages"][-2].tool_call_id
    assert x["messages"][-1].content.endswith("万元")
    assert await turn("B", "再查那张") is None
    await turn("A", "以后金额用元")
    y = await turn("B", Command(resume="quote-001"))
    assert y["messages"][-1].content.endswith("元") and not y["messages"][
        -1
    ].content.endswith("万元")
    z = await turn("A", "再查那张")
    assert z["last_quote"] == "quote-001"
    assert z["next_archive_sequence"] == 18
    await asyncio.gather(*(mem.drain(key) for key in mem.tail))
    rec = await mem.db.aget((*ns, "scenarios"), "xinghe")
    raw = await mem.db.aget((*ns, "raw"), rec.value["source"])
    assert "42万元" in raw.value["message"]["content"]
    print("PASS", "LIVE" if live else "OFFLINE", "证据序号", raw.value["sequence"])


async def main(live):
    if not live:

        async def fake(q):
            return {"id": q, "price_cents": 500000}

        return await demo(("深圳", "甲"), fake, False)

    import httpx
    from scripts.test_quote_harness import ADMIN_BASE_URL, login
    from packages.tooling.client import connect_mcp, discover_tools, invoke_tool

    async with httpx.AsyncClient(base_url=ADMIN_BASE_URL, timeout=10) as api:
        api.headers["Authorization"] = f"Bearer {await login(api)}"
        user = (await api.get("/api/v1/auth/me")).raise_for_status().json()["user"]

        async def real(q):
            r = await api.post("/api/v1/lab/mcp/customer-service/token")
            token = r.raise_for_status().json()["access_token"]
            async with connect_mcp(token) as client:
                if "get_quote" not in {t.name for t in await discover_tools(client)}:
                    raise PermissionError("get_quote 不可用")
                return await invoke_tool(client, "get_quote", {"quote_id": q})

        await demo((user["tenant_id"], user["user_id"]), real, True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true")
    if not __debug__:
        raise SystemExit("请关闭 -O 优化")
    asyncio.run(main(p.parse_args().live))
