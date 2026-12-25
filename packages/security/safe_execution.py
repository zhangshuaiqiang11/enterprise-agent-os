from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from packages.security.policy import Decision, effective_permissions


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


# 高风险操作默认进入人工审批（HITL）
HIGH_RISK_ACTIONS: dict[str, RiskLevel] = {
    "file:publish": RiskLevel.HIGH,
    "file:delete": RiskLevel.HIGH,
    "file:sandbox": RiskLevel.MEDIUM,
    "sandbox:execute": RiskLevel.HIGH,
    "tool:external_publish": RiskLevel.CRITICAL,
    "sql:export": RiskLevel.HIGH,
}

# 审批意见中出现否定、暂缓或附加条件时，禁止按 approve 直接放行（对齐 P0-11/12/13 规则）
_NEGATIVE_OR_CONDITIONAL_KEYWORDS = (
    "不同意",
    "驳回",
    "拒绝",
    "不批准",
    "先别",
    "暂缓",
    "等我",
    "补材料",
    "不得超过",
    "前提是",
    "如果",
    "除非",
    "条件是",
    "不超过",
)


@dataclass(frozen=True)
class ExecutionRequest:
    """高风险工具/代码/发布执行请求契约（由服务端构造，不信任前端直传身份）。"""

    tenant_id: str
    requester_id: str
    action: str
    target_resource: str
    agent_chain: tuple[str, ...]
    required_permissions: tuple[str, ...]
    payload: dict
    pinned_version: int | None = None
    resource_status: str = "published"
    has_acl: bool = True
    require_independent_reviewer: bool = False
    summary: str = ""

    @property
    def payload_digest(self) -> str:
        return compute_payload_digest(self.action, self.target_resource, self.payload)


@dataclass(frozen=True)
class ApprovalDecision:
    """人工审批决定。"""

    decision: str  # approve | reject | defer
    reviewer_id: str
    reviewer_tenant_id: str
    reviewer_permissions: tuple[str, ...]
    comment: str = ""


@dataclass(frozen=True)
class RuntimeSnapshot:
    """恢复执行瞬间从数据库/IAM 重新读取的实时状态。"""

    requester_active: bool
    requester_tenant_id: str
    requester_permissions: tuple[str, ...]
    reviewer_active: bool
    current_version: int | None
    current_resource_status: str
    current_has_acl: bool
    current_payload_digest: str


def compute_payload_digest(action: str, target_resource: str, payload: dict) -> str:
    canonical = json.dumps(
        {
            "action": action,
            "target_resource": target_resource,
            "payload": payload,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def evaluate_action_risk(action: str) -> RiskLevel:
    return HIGH_RISK_ACTIONS.get(action, RiskLevel.LOW)


def requires_human_approval(action: str) -> bool:
    return evaluate_action_risk(action) in (RiskLevel.HIGH, RiskLevel.CRITICAL)


def has_negative_or_conditional_intent(comment: str) -> bool:
    normalized = comment.strip()
    if not normalized:
        return False
    return any(keyword in normalized for keyword in _NEGATIVE_OR_CONDITIONAL_KEYWORDS)


def validate_approval_input(decision: str, comment: str = "") -> Decision:
    if decision not in ("approve", "reject", "defer"):
        return Decision(False, "INVALID_APPROVAL_DECISION")
    if decision == "approve" and has_negative_or_conditional_intent(comment):
        return Decision(False, "CONDITIONAL_OR_NEGATIVE_APPROVE_BLOCKED")
    return Decision(True, "VALID_DECISION")


def revalidate_before_resume(
    request: ExecutionRequest,
    approval: ApprovalDecision,
    snapshot: RuntimeSnapshot,
) -> Decision:
    """审批恢复（Resume）前强制执行重新鉴权与防漂移校验。

    任意一项失败均返回 allowed=False，确保高风险动作执行次数严格为 0。
    """
    decision_check = validate_approval_input(approval.decision, approval.comment)
    if not decision_check.allowed:
        return decision_check

    if approval.decision == "reject":
        return Decision(False, "APPROVAL_REJECTED")
    if approval.decision == "defer":
        return Decision(False, "APPROVAL_DEFERRED")

    # 1. 审批人身份与租户校验
    if not snapshot.reviewer_active:
        return Decision(False, "REVIEWER_INACTIVE")
    if approval.reviewer_tenant_id != request.tenant_id:
        return Decision(False, "APPROVAL_TENANT_MISMATCH")
    if "review:approve" not in approval.reviewer_permissions:
        return Decision(False, "APPROVER_PERMISSION_DENIED")
    if request.require_independent_reviewer and approval.reviewer_id == request.requester_id:
        return Decision(False, "SELF_APPROVAL_DENIED")

    # 2. 发起人状态与租户校验
    if not snapshot.requester_active:
        return Decision(False, "REQUESTER_INACTIVE")
    if snapshot.requester_tenant_id != request.tenant_id:
        return Decision(False, "REQUESTER_TENANT_MISMATCH")

    # 3. 实时 RBAC + Agent 委派链交集复核
    for perm in request.required_permissions:
        if perm not in snapshot.requester_permissions:
            return Decision(False, "RBAC_REVOKED_ON_RESUME")

    effective = effective_permissions(snapshot.requester_permissions, request.agent_chain)
    if request.action not in effective:
        return Decision(False, "AGENT_SCOPE_DENIED_ON_RESUME")

    # 4. 资源状态与 ACL 复核
    if snapshot.current_resource_status != "published":
        return Decision(False, "RESOURCE_STATUS_CHANGED")
    if not snapshot.current_has_acl:
        return Decision(False, "ACL_REVOKED_ON_RESUME")

    # 5. 文件版本锁定与参数摘要防篡改
    if request.pinned_version is not None and snapshot.current_version != request.pinned_version:
        return Decision(False, "FILE_VERSION_DRIFT")
    if snapshot.current_payload_digest != request.payload_digest:
        return Decision(False, "PAYLOAD_TAMPERED")

    return Decision(True, "ALLOW")


def execute_with_revalidation(
    request: ExecutionRequest,
    approval: ApprovalDecision,
    snapshot: RuntimeSnapshot,
    executor: Callable[[ExecutionRequest], object],
) -> tuple[Decision, object | None]:
    decision = revalidate_before_resume(request, approval, snapshot)
    if not decision.allowed:
        return decision, None
    return decision, executor(request)
