"""Day 05 · 04/10　高风险操作 HITL 审批、Interrupt/Resume 与恢复时重新鉴权自测。

运行命令：
    uv run python -m scripts.labs.day05_04
"""

from __future__ import annotations

from dataclasses import replace

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from packages.agents.safe_execution import build_safe_execution_graph
from packages.security.safe_execution import ExecutionRequest, RuntimeSnapshot


def _base_request() -> ExecutionRequest:
    return ExecutionRequest(
        tenant_id="shenzhen",
        requester_id="user-002",
        action="tool:external_publish",
        target_resource="drama-ep03/delivery-pack",
        agent_chain=("producer-agent", "execution-agent"),
        required_permissions=("agent:invoke", "tool:external_publish"),
        payload={"episode": 3, "channel": "partner-cdn"},
        pinned_version=1,
        require_independent_reviewer=True,
        summary="对外发布《夜班》第 3 集交付包（v1）",
    )


def _base_snapshot(req: ExecutionRequest) -> RuntimeSnapshot:
    return RuntimeSnapshot(
        requester_active=True,
        requester_tenant_id=req.tenant_id,
        requester_permissions=("agent:invoke", "tool:external_publish"),
        reviewer_active=True,
        current_version=1,
        current_resource_status="published",
        current_has_acl=True,
        current_payload_digest=req.payload_digest,
    )


def run_case(label: str, req: ExecutionRequest, snapshot: RuntimeSnapshot, resume_payload: dict, expected_reason: str, expected_exec: int):
    executions = []

    def executor(item: ExecutionRequest):
        executions.append(item.target_resource)
        return {"published": item.target_resource, "version": item.pinned_version}

    graph = build_safe_execution_graph(
        snapshot_loader=lambda _: snapshot,
        executor=executor,
        checkpointer=MemorySaver(),
    )
    config = {"configurable": {"thread_id": f"lab-{label}"}}
    first = graph.invoke({"request": req}, config=config)
    assert "__interrupt__" in first, f"{label}: 应当先进入 interrupt"
    assert executions == [], f"{label}: 审批前严禁执行"

    final = graph.invoke(Command(resume=resume_payload), config=config)
    assert final["decision_reason"] == expected_reason, (label, final["decision_reason"], expected_reason)
    assert len(executions) == expected_exec, (label, len(executions), expected_exec)
    print(f"{label} | reason={final['decision_reason']} | phase={final['phase']} | exec={len(executions)}")


def main() -> None:
    req = _base_request()
    snap = _base_snapshot(req)
    approver = {
        "decision": "approve",
        "reviewer_id": "user-001",
        "reviewer_tenant_id": "shenzhen",
        "reviewer_permissions": ["review:approve"],
        "comment": "已核对交付清单，准予发布",
    }

    run_case("正常审批通过", req, snap, approver, "ALLOW", 1)
    run_case("明确驳回", req, snap, {**approver, "decision": "reject", "comment": "驳回，素材未复核"}, "APPROVAL_REJECTED", 0)
    run_case("附条件同意拦截", req, snap, {**approver, "comment": "批准，预算不得超过 5000 元"}, "CONDITIONAL_OR_NEGATIVE_APPROVE_BLOCKED", 0)
    run_case("发起人自批拦截", req, snap, {**approver, "reviewer_id": "user-002"}, "SELF_APPROVAL_DENIED", 0)
    run_case("等待期间权限被撤回", req, replace(snap, requester_permissions=("agent:invoke",)), approver, "RBAC_REVOKED_ON_RESUME", 0)
    run_case("等待期间文件换新版", req, replace(snap, current_version=2), approver, "FILE_VERSION_DRIFT", 0)
    run_case("等待期间参数被篡改", req, replace(snap, current_payload_digest="bad-digest"), approver, "PAYLOAD_TAMPERED", 0)

    print("PASS 7/7 | Day 05-04 审批中断、恢复重鉴权与零执行拦截全部通过")


if __name__ == "__main__":
    main()
