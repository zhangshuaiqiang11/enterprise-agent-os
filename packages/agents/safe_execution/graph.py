from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from packages.security.safe_execution import (
    ApprovalDecision,
    ExecutionRequest,
    RiskLevel,
    RuntimeSnapshot,
    evaluate_action_risk,
    requires_human_approval,
    revalidate_before_resume,
)


class SafeExecutionState(TypedDict, total=False):
    request: ExecutionRequest
    risk_level: str
    phase: str
    approval_required: bool
    decision_reason: str
    executed: bool
    result: Any


def build_safe_execution_graph(
    *,
    snapshot_loader: Callable[[ExecutionRequest], RuntimeSnapshot],
    executor: Callable[[ExecutionRequest], Any],
    checkpointer: Any = None,
):
    """构建支持 HITL Interrupt / Resume 与恢复时重新鉴权的安全执行图。"""

    def assess_risk(state: SafeExecutionState) -> dict:
        req = state["request"]
        risk = evaluate_action_risk(req.action)
        need_approval = requires_human_approval(req.action) or req.require_independent_reviewer
        return {
            "risk_level": str(risk),
            "approval_required": need_approval,
            "phase": "waiting_approval" if need_approval else "ready_to_execute",
            "executed": False,
        }

    def route_after_risk(state: SafeExecutionState) -> str:
        return "request_approval" if state.get("approval_required") else "direct_execute"

    def request_approval(state: SafeExecutionState) -> dict:
        req = state["request"]
        payload = interrupt(
            {
                "action": req.action,
                "target_resource": req.target_resource,
                "risk_level": state.get("risk_level", str(RiskLevel.HIGH)),
                "pinned_version": req.pinned_version,
                "payload_digest": req.payload_digest,
                "summary": req.summary or f"请求执行高风险操作：{req.action} -> {req.target_resource}",
                "options": ["approve", "reject", "defer"],
            }
        )

        if not isinstance(payload, dict):
            return {
                "phase": "blocked",
                "decision_reason": "INVALID_APPROVAL_PAYLOAD",
                "executed": False,
                "result": None,
            }

        approval = ApprovalDecision(
            decision=str(payload.get("decision", "")),
            reviewer_id=str(payload.get("reviewer_id", "")),
            reviewer_tenant_id=str(payload.get("reviewer_tenant_id", "")),
            reviewer_permissions=tuple(payload.get("reviewer_permissions", ())),
            comment=str(payload.get("comment", "")),
        )

        # Resume 瞬间重新拉取最新权限、资源状态、文件版本与请求摘要
        snapshot = snapshot_loader(req)
        reauth = revalidate_before_resume(req, approval, snapshot)
        if not reauth.allowed:
            return {
                "phase": "deferred" if reauth.reason == "APPROVAL_DEFERRED" else "blocked",
                "decision_reason": reauth.reason,
                "executed": False,
                "result": None,
            }

        output = executor(req)
        return {
            "phase": "completed",
            "decision_reason": reauth.reason,
            "executed": True,
            "result": output,
        }

    def direct_execute(state: SafeExecutionState) -> dict:
        req = state["request"]
        snapshot = snapshot_loader(req)
        # 低风险操作同样执行最小权限复核
        dummy_approval = ApprovalDecision(
            decision="approve",
            reviewer_id=req.requester_id,
            reviewer_tenant_id=req.tenant_id,
            reviewer_permissions=("review:approve",),
            comment="low-risk-auto",
        )
        check = revalidate_before_resume(req, dummy_approval, snapshot)
        if not check.allowed:
            return {
                "phase": "blocked",
                "decision_reason": check.reason,
                "executed": False,
                "result": None,
            }
        output = executor(req)
        return {
            "phase": "completed",
            "decision_reason": check.reason,
            "executed": True,
            "result": output,
        }

    builder = StateGraph(SafeExecutionState)
    builder.add_node("assess_risk", assess_risk)
    builder.add_node("request_approval", request_approval)
    builder.add_node("direct_execute", direct_execute)

    builder.add_edge(START, "assess_risk")
    builder.add_conditional_edges(
        "assess_risk",
        route_after_risk,
        {
            "request_approval": "request_approval",
            "direct_execute": "direct_execute",
        },
    )
    builder.add_edge("request_approval", END)
    builder.add_edge("direct_execute", END)

    return builder.compile(checkpointer=checkpointer)
