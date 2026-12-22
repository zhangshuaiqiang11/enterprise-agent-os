from typing import TypedDict, Literal

from langgraph.graph import StateGraph, START, END
from langgraph.types import Command

# 直接复用 Day03 第02课的报价 Graph
from scripts.labs import day03_02 as old

# =====================================================
# 1. 初始化已有的报价工作流
# =====================================================

lookup = old.build_graph()


# 教学模拟数据
# 最近三个月的月末价格
# 按时间从早到晚排列，金额单位为分

history = {
    "quote-001": [
        120000,
        125000,
        128050,
    ]
}


# =====================================================
# 2. 定义外部输入
# =====================================================


class Request(TypedDict):

    question: str

    want_trend: bool


# =====================================================
# 3. 定义工作流内部状态
# =====================================================


class State(Request, total=False):

    quote_id: str

    status: str

    answer: str

    tool_calls: int


# =====================================================
# 4. Router 路由器
# =====================================================


def router(
    s: State,
) -> Command[Literal["direct", "supervisor"]]:

    return Command(goto="supervisor" if s["want_trend"] else "direct")


# =====================================================
# 5. 报价业务工作流适配器
# =====================================================


def quote(s: State):

    out = lookup.invoke(
        {
            "question": s["question"],
        }
    )

    # 只向父图返回需要的字段
    return {
        k: out[k]
        for k in (
            "quote_id",
            "status",
            "answer",
            "tool_calls",
        )
        if k in out
    }


# =====================================================
# 6. Supervisor 监督调度器
# =====================================================


def supervisor(
    s: State,
) -> Command[
    Literal[
        "query",
        "trend",
        "__end__",
    ]
]:

    # 第一次进入，还没有执行报价查询
    if "status" not in s:

        return Command(goto="query")

    # 查询失败、权限拒绝、参数缺失等
    # 保留业务状态，停止后续分析
    if s["status"] != "completed":

        return Command(goto=END)

    # 报价查询成功，进入趋势分析
    return Command(goto="trend")


# =====================================================
# 7. 趋势分析节点
# =====================================================


def trend(s: State):

    prices = history.get(
        s["quote_id"],
        [],
    )

    # 历史数据不足，或者计算基准异常
    if len(prices) != 3 or prices[0] <= 0:

        return {
            "status": "partial",
            "answer": (s["answer"] + " 暂无法计算三个月首尾涨跌幅。"),
        }

    change = (prices[-1] - prices[0]) / prices[0]

    return {"answer": (s["answer"] + f" 三个月末价首尾涨跌幅 {change:+.2%}。")}


# =====================================================
# 8. 组装 LangGraph
# =====================================================

g = StateGraph(
    State,
    input_schema=Request,
)

g.add_node("router", router)

g.add_node("direct", quote)

g.add_node("supervisor", supervisor)

g.add_node("query", quote)

g.add_node("trend", trend)


# 固定执行路径

g.add_edge(START, "router")

g.add_edge("direct", END)

g.add_edge("query", "supervisor")

g.add_edge("trend", END)


# 编译工作流

app = g.compile()


# =====================================================
# 9. 自动化测试与实时节点观测
# =====================================================


def check(
    case,
    want,
    expected,
    calls,
    analyzed,
):

    data = {
        "question": old.CASES[case][0],
        "want_trend": want,
    }

    path = []

    result = {}

    config = {
        "run_name": (f"day04-{case}-{want}-{expected}"),
        "recursion_limit": 8,
    }

    for event in app.stream(
        data,
        config=config,
        stream_mode="updates",
    ):

        for node, patch in event.items():

            path.append(node)

            result.update(patch or {})

            print(node, patch)

    # 验证最终状态
    assert result["status"] == expected

    # 验证报价工具调用次数
    assert result["tool_calls"] == calls

    # 验证是否执行趋势分析
    assert path.count("trend") == int(analyzed)

    # 复杂任务应该进入两次 Supervisor
    assert path.count("supervisor") == 2 * int(want)

    # 验证趋势数值
    if analyzed and expected == "completed":

        assert "+6.71%" in result["answer"]

    print(
        "PASS",
        " → ".join(path),
        result["answer"],
        "\n",
    )


# =====================================================
# 10. 七组验收场景
# =====================================================

# 场景一：普通报价查询
check(
    "ok",
    False,
    "completed",
    1,
    False,
)

# 场景二：报价查询与趋势分析
check(
    "ok",
    True,
    "completed",
    1,
    True,
)

# 场景三：缺少报价编号
check(
    "missing",
    True,
    "waiting_input",
    0,
    False,
)

# 场景四：权限拒绝
check(
    "denied",
    True,
    "denied",
    1,
    False,
)

# 场景五：资源不存在
check(
    "absent",
    True,
    "not_found",
    1,
    False,
)

# 场景六：报价数据校验失败
check(
    "bad",
    True,
    "failed",
    1,
    False,
)

# 场景七：模拟历史数据缺失
# 这里只清空当前进程里的模拟字典
history.clear()

check(
    "ok",
    True,
    "partial",
    1,
    True,
)
