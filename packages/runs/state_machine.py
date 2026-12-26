"""Agent Run 状态机：一次 Agent 执行的运行档案。

Celery 只是派单工具，Run 才是平台自己的账本：
状态流转有规矩，非法流转直接报错；幂等键防重复提交。
"""

from enum import StrEnum


class RunStatus(StrEnum):
    PENDING = "pending"  # 已创建，排队等执行
    RUNNING = "running"  # Worker 正在执行
    WAITING_APPROVAL = "waiting_approval"  # 等人工审批
    SUCCEEDED = "succeeded"  # 成功（终态）
    FAILED = "failed"  # 失败（终态，可重试新建）
    CANCELLED = "cancelled"  # 已取消（终态）


# 合法流转表：不在表里的流转一律拒绝
ALLOWED_TRANSITIONS: dict[RunStatus, set[RunStatus]] = {
    RunStatus.PENDING: {RunStatus.RUNNING, RunStatus.CANCELLED},
    RunStatus.RUNNING: {
        RunStatus.WAITING_APPROVAL,
        RunStatus.SUCCEEDED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
    },
    RunStatus.WAITING_APPROVAL: {RunStatus.RUNNING, RunStatus.CANCELLED},
    RunStatus.SUCCEEDED: set(),  # 终态：成功了不能再变
    RunStatus.FAILED: set(),  # 终态：重试 = 新建一个 Run
    RunStatus.CANCELLED: set(),  # 终态：取消了不能复活
}


class InvalidTransition(Exception):
    """非法状态流转。"""


def transition(current: RunStatus, target: RunStatus) -> RunStatus:
    """校验并执行一次状态流转，非法则抛错。"""
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransition(f"{current} -> {target} 不允许")
    return target
