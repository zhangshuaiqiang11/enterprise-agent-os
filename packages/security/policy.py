from dataclasses import dataclass

DEFAULT_FILE_CHAIN = ("producer-agent", "file-agent")


@dataclass(frozen=True)
class AgentPolicy:

    agent_id: str

    allowed_actions: frozenset[str]


# 当前由服务端维护
# 后续接入 Agent 注册中心与策略管理
AGENT_POLICIES = {
    "customer-service": AgentPolicy(
        agent_id="customer-service",
        allowed_actions=frozenset({"quote:read"}),
    ),
    "pricing-agent": AgentPolicy(
        agent_id="pricing-agent",
        allowed_actions=frozenset({"quote:read", "quote:cost"}),
    ),
    "lab-producer": AgentPolicy(
        agent_id="lab-producer",
        allowed_actions=frozenset({"lab:asset:read"}),
    ),
    "lab-editor": AgentPolicy(
        agent_id="lab-editor",
        allowed_actions=frozenset({"lab:asset:read"}),
    ),
    "producer-agent": AgentPolicy(
        agent_id="producer-agent",
        allowed_actions=frozenset(
            {
                "file:read",
                "file:bind",
                "file:sandbox",
                "file:publish",
                "sandbox:execute",
                "tool:external_publish",
            }
        ),
    ),
    "file-agent": AgentPolicy(
        agent_id="file-agent",
        allowed_actions=frozenset({"file:read"}),
    ),
    "sandbox-agent": AgentPolicy(
        agent_id="sandbox-agent",
        allowed_actions=frozenset({"file:read", "file:sandbox"}),
    ),
    "execution-agent": AgentPolicy(
        agent_id="execution-agent",
        allowed_actions=frozenset(
            {
                "file:read",
                "file:publish",
                "sandbox:execute",
                "tool:external_publish",
            }
        ),
    ),
}

# 允许的 Agent 委派关系
DELEGATION_EDGES = frozenset(
    {
        ("customer-service", "pricing-agent"),
        ("lab-producer", "lab-editor"),
        ("producer-agent", "file-agent"),
        ("producer-agent", "sandbox-agent"),
        ("producer-agent", "execution-agent"),
    }
)


@dataclass(frozen=True)
class Decision:

    allowed: bool

    reason: str


def effective_permissions(
    user_permissions: tuple[str, ...], agent_chain: tuple[str, ...]
) -> frozenset[str]:

    if not agent_chain:
        return frozenset()

    permissions = set(user_permissions)

    if "agent:invoke" not in permissions:
        return frozenset()

    for index, agent_id in enumerate(agent_chain):

        policy = AGENT_POLICIES.get(agent_id)

        # 未注册的 Agent 默认拒绝
        if policy is None:
            return frozenset()

        # 校验跨 Agent 委派关系
        if index > 0:

            previous_agent = agent_chain[index - 1]

            edge = (previous_agent, agent_id)

            if edge not in DELEGATION_EDGES:
                return frozenset()

        # 每一跳只能缩小权限范围
        permissions.intersection_update(policy.allowed_actions)

    return frozenset(permissions)


def authorize(
    user_permissions: tuple[str, ...],
    agent_chain: tuple[str, ...],
    action: str,
    resource_status: str,
    has_acl: bool,
) -> Decision:

    if "agent:invoke" not in user_permissions:
        return Decision(False, "AGENT_ACCESS_DENIED")

    # RBAC
    if action not in user_permissions:
        return Decision(False, "RBAC_DENIED")

    # Agent 权限边界
    permissions = effective_permissions(user_permissions, agent_chain)

    if action not in permissions:
        return Decision(False, "AGENT_SCOPE_DENIED")

    # ABAC
    if resource_status != "published":
        return Decision(False, "RESOURCE_STATUS_DENIED")

    # ACL
    if not has_acl:
        return Decision(False, "ACL_DENIED")

    return Decision(True, "ALLOW")
