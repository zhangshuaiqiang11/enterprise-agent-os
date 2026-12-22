import asyncio

from typing import TypedDict

from langgraph.errors import (
    NodeError,
    NodeTimeoutError,
)

from langgraph.graph import (
    StateGraph,
    START,
    END,
)

from langgraph.runtime import Runtime

from langgraph.types import (
    Command,
    RetryPolicy,
)

# =====================================================
# 1. 工作流状态
# =====================================================


class State(TypedDict, total=False):

    case: str

    quote_id: str

    fact: str

    status: str

    answer: str


# =====================================================
# 2. 自定义异常分类
# =====================================================


class Transient(Exception):
    """临时性服务异常"""

    pass


class RateLimited(Exception):
    """请求限流"""

    pass


# =====================================================
# 3. 运行时观测
# =====================================================


def mark(rt, name):

    # 当前节点第几次尝试
    n = rt.execution_info.node_attempt

    # 将自定义事件实时发送给调用方
    rt.stream_writer(f"{name}#{n}")

    return n


# =====================================================
# 4. 模拟 MCP 报价查询节点
# =====================================================


async def query(
    state: State,
    runtime: Runtime,
):

    n = mark(runtime, "query")

    case = state["case"]

    # 场景：没有权限
    if case == "denied":

        raise PermissionError("403")

    # 场景：限流，建议等待10秒
    # 已经超过本次实验的总预算
    if case == "limited":

        raise RateLimited("429: Retry-After=10")

    # 场景：任务整体超时
    if case == "deadline":

        await asyncio.sleep(3)

    # 场景：持续服务故障
    # 或第一次查询失败
    if case == "down" or (case == "retry" and n == 1):

        raise Transient("503")

    # 模拟报价数据
    price = -1 if case == "invalid" else 520000

    # 业务事实校验
    if type(price) is not int or price < 0:

        return {
            "status": "invalid",
            "answer": "报价数据异常，暂不展示。",
        }

    yuan, cents = divmod(price, 100)

    return {"fact": (f"{state['quote_id']} 报价为 " f"{yuan:,}.{cents:02d}元。")}


# =====================================================
# 5. MCP 异常兜底
# =====================================================


def query_error(
    state: State,
    error: NodeError,
):

    exc = error.error

    # 权限问题，禁止重试
    if isinstance(exc, PermissionError):

        return {
            "status": "denied",
            "answer": "无权访问该报价。",
        }

    # 限流等待超过预算
    if isinstance(exc, RateLimited):

        return {
            "status": "limited",
            "answer": "请求受限，请稍后再试。",
        }

    # 临时故障重试耗尽
    if isinstance(
        exc,
        (Transient, NodeTimeoutError),
    ):

        return {
            "status": "unavailable",
            "answer": "暂时无法核实最新报价。",
        }

    # 未知程序错误继续抛出
    raise exc


# =====================================================
# 6. 统一结果生成
# =====================================================


def result(
    state,
    status,
    prefix,
):

    return {
        "status": status,
        "answer": prefix + state["fact"],
    }


# =====================================================
# 7. 主模型节点
# =====================================================


async def primary(
    state: State,
    runtime: Runtime,
):

    n = mark(runtime, "primary")

    # 第一次模型调用超时
    if state["case"] == "slow" and n == 1:

        await asyncio.sleep(1)

    # 主模型持续故障
    if state["case"] in (
        "backup",
        "both",
    ):

        raise Transient("模型服务 503")

    return result(
        state,
        "ok",
        "您好，",
    )


# =====================================================
# 8. 备用模型节点
# =====================================================


async def backup(
    state: State,
    runtime: Runtime,
):

    mark(runtime, "backup")

    # 主备模型全部故障
    if state["case"] == "both":

        raise Transient("备用服务 503")

    return result(
        state,
        "backup_ok",
        "查询结果如下，",
    )


# =====================================================
# 9. 模型错误处理与降级
# =====================================================


def on_model_error(
    state: State,
    error: NodeError,
):

    # 只处理预期故障
    if not isinstance(
        error.error,
        (
            Transient,
            NodeTimeoutError,
        ),
    ):

        raise error.error

    # 主模型重试耗尽
    # 动态跳转到备用模型
    if error.node == "primary":

        return Command(goto="backup")

    # 备用模型也失败
    # 使用已核验的业务事实生成模板
    return result(
        state,
        "template",
        "",
    )


# =====================================================
# 10. 通用重试策略
# =====================================================

policy = RetryPolicy(
    max_attempts=2,
    initial_interval=0.05,
    # 测试时关闭随机抖动
    jitter=False,
    retry_on=(
        Transient,
        NodeTimeoutError,
    ),
)


# =====================================================
# 11. 构建 LangGraph
# =====================================================

g = StateGraph(State)


g.add_node(
    "query",
    query,
    # 单次查询最多500毫秒
    timeout=0.5,
    retry_policy=policy,
    error_handler=query_error,
)


g.add_node(
    "primary",
    primary,
    # 单次模型调用最多200毫秒
    timeout=0.2,
    retry_policy=policy,
    error_handler=on_model_error,
    # 声明可能发生的动态跳转
    destinations=("backup",),
)


g.add_node(
    "backup",
    backup,
    timeout=0.2,
    error_handler=on_model_error,
)


g.add_edge(
    START,
    "query",
)


# 查询失败时直接结束
# 查询成功时进入主模型

g.add_conditional_edges(
    "query",
    lambda s: (END if s.get("status") else "primary"),
    ["primary", END],
)


graph = g.compile()


# =====================================================
# 12. 整个任务的时间预算
# =====================================================


async def run(case):

    path = []

    # 普通任务总预算2秒
    # deadline场景总预算150毫秒
    timer = asyncio.timeout(0.15 if case == "deadline" else 2.0)

    try:

        async with timer:

            async for mode, data in graph.astream(
                {
                    "case": case,
                    "quote_id": "quote-001",
                },
                config={
                    "run_name": "day03_09_" + case,
                },
                stream_mode=[
                    "custom",
                    "values",
                ],
            ):

                # 实时打印节点执行路径
                if mode == "custom":

                    path.append(data)

                    print(
                        data,
                        end="  ",
                        flush=True,
                    )

                else:

                    final = data

    except TimeoutError:

        # 区分整体超时与其他来源的超时
        if not timer.expired():
            raise

        final = {
            "status": "deadline",
            "answer": "本次请求超时。",
        }

    print(
        final["status"],
        final["answer"],
    )

    return final, path


# =====================================================
# 13. 自动化故障注入测试
# =====================================================


async def main():

    # 场景：预期状态、预期节点尝试总数

    tests = {
        "normal": ("ok", 2),
        "retry": ("ok", 3),
        "slow": ("ok", 3),
        "backup": ("backup_ok", 4),
        "both": ("template", 4),
        "denied": ("denied", 1),
        "limited": ("limited", 1),
        "invalid": ("invalid", 1),
        "down": ("unavailable", 2),
        "deadline": ("deadline", 1),
    }

    for case, (status, count) in tests.items():

        print(
            case,
            end="  ",
        )

        out, path = await run(case)

        # 验证最终业务状态
        # 验证节点执行次数
        assert out["status"] == status and len(path) == count, (
            case,
            out,
            path,
        )

        # 只有成功获取事实的任务才能展示金额
        assert ("5,200.00元" in out["answer"]) == (
            status
            in {
                "ok",
                "backup_ok",
                "template",
            }
        )

    print(
        "PASS",
        len(tests),
    )


if __name__ == "__main__":

    asyncio.run(main())
