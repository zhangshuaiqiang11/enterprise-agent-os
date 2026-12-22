import asyncio
import json

from uuid import uuid4

from langchain_core.messages import (
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from langchain_core.messages.utils import (
    count_tokens_approximately as tokens,
)

from langgraph.graph import (
    StateGraph,
    START,
    END,
)

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.runtime import Runtime
from langgraph.types import Command

# 直接复用 Day03/07 已经实现的能力
from scripts.labs.day03_07 import (
    State,
    Ctx,
    Memory,
    msg,
    business,
)

# =====================================================
# 1. 平台能力：上下文预算管理
# =====================================================


def pack(rules, task, optional, budget):

    def render(text):
        return [
            SystemMessage(text),
            HumanMessage(task),
        ]

    def size(text):
        return tokens(
            render(text),
            chars_per_token=1.5,
        )

    # 必需内容不能被静默删除
    if size(rules) > budget:
        raise ValueError("必需内容超预算，停止生成草稿")

    skipped = []

    # 按优先级尝试加入可选指令
    for name, hint in optional:

        trial = rules + "\n" + hint

        if size(trial) <= budget:
            rules = trial
        else:
            skipped.append(name)

    return (
        render(rules),
        size(rules),
        skipped,
    )


# =====================================================
# 2. 状态扩展：增加上下文观测数据
# =====================================================


class Lab(State, total=False):
    audit: dict


# =====================================================
# 3. 业务适配：挑选真实有效的报价信息
# =====================================================


def preview(
    state: Lab,
    runtime: Runtime[Ctx],
):

    h = state["messages"]

    # 只有本轮完成报价查询才生成草稿上下文
    if not isinstance(h[-2], ToolMessage):
        return {"audit": {}}

    call = h[-3]
    result = h[-2]

    data = json.loads(result.content)

    q = state["last_quote"]

    # 验证工具调用、业务编号、金额
    if (
        call.tool_calls[0]["id"] != result.tool_call_id
        or data["id"] != q
        or type(data["price_cents"]) is not int
        or data["price_cents"] < 0
    ):
        raise ValueError("本轮报价证据不合法")

    # 从上一课的记忆视图读取用户偏好
    unit = runtime.context.view.get(
        "unit",
        "元",
    )

    if unit not in ("元", "万元"):
        raise ValueError("单位异常")

    # 白名单提取业务事实
    facts = {
        "id": q,
        "price_cents": data["price_cents"],
        "unit": unit,
    }

    # 必需指令
    rules = "生成公开报价草稿。" "只用本次核验数据，金额从分换算。"

    # 当前任务
    task = "请按指定单位展示报价。数据：" + json.dumps(
        facts,
        ensure_ascii=False,
    )

    # 模拟两份不同长度的受信任格式指令
    optional = [
        (
            "long_style",
            "使用简短礼貌的表达。" * 150,
        ),
        (
            "short_style",
            "限一句话。",
        ),
    ]

    # 控制上下文预算
    selected, used, skipped = pack(
        rules,
        task,
        optional,
        256,
    )

    # 实验环境允许查看模拟数据
    # 生产环境应避免记录原始敏感内容
    return {
        "audit": {
            "history_count": len(h),
            "kept": len(selected),
            "estimated": used,
            "skipped": skipped,
            "preview": [m.content for m in selected],
        }
    }


# =====================================================
# 4. LangGraph 运行时编排
# =====================================================


async def main():

    mem = Memory()

    # 模拟报价发生变化
    prices = iter(
        [
            500000,
            520000,
            520000,
        ]
    )

    async def lookup(q):

        return {
            "id": q,
            "price_cents": next(prices),
        }

    g = StateGraph(
        Lab,
        context_schema=Ctx,
    )

    # 复用上一课的记忆读取
    g.add_node("recall", mem.before)

    # 复用上一课的业务查询和中断恢复
    g.add_node("business", business)

    # 今天新增的上下文构建节点
    g.add_node("pack_draft", preview)

    # 复用上一课的记忆归档
    g.add_node("archive", mem.after)

    g.add_edge(START, "recall")
    g.add_edge("recall", "business")
    g.add_edge("business", "pack_draft")
    g.add_edge("pack_draft", "archive")
    g.add_edge("archive", END)

    graph = g.compile(
        checkpointer=InMemorySaver(),
        store=mem.db,
    )

    # 同一用户的两个会话
    ids = {key: str(uuid4()) for key in ("A", "B")}

    async def turn(key, value):

        tid = ids[key]

        c = Ctx(
            ("demo", "u1", "customer-service"),
            tid,
            lookup,
            mem,
            30000,
        )

        cfg = {
            "configurable": {
                "thread_id": tid,
            },
            "run_name": "day03_08",
            "metadata": {
                "thread_id": tid,
            },
        }

        payload = (
            value
            if isinstance(value, Command)
            else {"messages": [msg(HumanMessage, value)]}
        )

        # 动态观察每个节点执行过程
        async for event in graph.astream(
            payload,
            cfg,
            context=c,
            stream_mode="updates",
        ):

            print(key, list(event))

        return await graph.aget_state(cfg)

    # =================================================
    # 5. 自动化验收测试
    # =================================================

    # 测试1：长期偏好写入
    await turn("A", "以后金额用万元")

    # 测试2：第一次报价5000元
    await turn("A", "查quote-001")

    # 测试3：第二次报价5200元
    a = await turn("A", "再查那张")

    log = a.values["audit"]

    print(log)

    # 验证旧价格不会进入新上下文
    assert "500000" not in str(log)
    assert "520000" in str(log)

    # 验证超长内容被拒绝
    assert log["skipped"] == ["long_style"]

    # 验证上下文没有超过实验预算
    assert log["estimated"] <= 256

    # 测试4：新会话没有上一张报价编号
    b = await turn("B", "再查那张")

    assert b.next == ("business",)

    # 测试5：等待期间修改长期偏好
    await turn("A", "以后金额用元")

    # 测试6：用户补充报价编号
    b = await turn(
        "B",
        Command(resume="quote-001"),
    )

    print(b.values["audit"])

    # 验证恢复后使用最新偏好
    assert b.values["messages"][-1].content == "quote-001 5,200.00元"

    await mem.drain(("demo", "u1", "customer-service"))

    # 测试7：必需内容本身超预算
    try:

        pack(
            "规则",
            "查询" * 500,
            [],
            256,
        )

    except ValueError:

        print("PASS")

    else:

        raise AssertionError("超预算仍放行")


if __name__ == "__main__":
    asyncio.run(main())
