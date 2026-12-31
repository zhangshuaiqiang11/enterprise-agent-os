"""对话真正调工具前，按本资源实际存在的权限层检查。没跑到的层不记。"""

from packages.adapters.registry import DEPARTMENT_PERMISSIONS
from packages.database.session import SessionLocal
from packages.department_agents.cases import CASES
from packages.repositories.agent_repository import AgentRepository
from packages.repositories.department_case_repository import DepartmentCaseRepository
from packages.orchestration.chat_progress import progress_step


QUOTE_ANALYSIS_PERMISSIONS = frozenset(
    {"quote:read", "file:read", "file:bind", "file:sandbox"}
)


def _layer(name: str, allowed: bool, reason: str, detail: str) -> dict:
    return {
        "layer": name,
        "allowed": allowed,
        "reason": reason,
        "detail": detail,
    }


def auth_meta(layers: list[dict], **extra) -> dict:
    allowed = all(item["allowed"] for item in layers) if layers else bool(extra.get("allowed", True))
    denied_layer = next((item["layer"] for item in layers if not item["allowed"]), None)
    return {
        "allowed": allowed,
        "auth_layers": layers,
        "denied_layer": denied_layer,
        **extra,
    }


async def tenant_has_agent(user, agent_id: str) -> bool:
    with progress_step("config", "读取租户能力配置"):
        async with SessionLocal() as db:
            agents = await AgentRepository(db).list_enabled(
                tenant_id=user.tenant_id,
                agent_id=agent_id,
            )
    return bool(agents)


def check_department_role(user) -> dict:
    missing = sorted(DEPARTMENT_PERMISSIONS - set(user.permissions))
    if missing:
        return auth_meta(
            [_layer("RBAC", False, "RBAC_DENIED", "缺少 " + "、".join(missing))]
        )
    return auth_meta(
        [_layer("RBAC", True, "ALLOW", "当前角色具备 agent:invoke 与 dept:run")]
    )


async def check_department_capability(user, agent_id: str) -> dict:
    if not await tenant_has_agent(user, agent_id):
        return auth_meta(
            [_layer("ABAC", False, "TENANT_AGENT_DENIED", "当前事业部未启用该能力")]
        )
    return auth_meta(
        [_layer("ABAC", True, "ALLOW", "当前事业部已启用该能力")]
    )


async def check_department_case(user, agent_id: str, case_id: str) -> dict:
    if (user.tenant_id, agent_id, case_id) not in CASES:
        return auth_meta(
            [
                _layer(
                    "ABAC",
                    False,
                    "RESOURCE_TENANT_DENIED",
                    "业务单不属于当前事业部或不存在",
                )
            ]
        )

    async with SessionLocal() as db:
        granted = await DepartmentCaseRepository(db).has_grant(
            tenant_id=user.tenant_id,
            agent_id=agent_id,
            case_id=case_id,
            user_id=user.user_id,
        )
    if not granted:
        return auth_meta(
            [
                _layer("ABAC", True, "ALLOW", "当前事业部已启用该能力，业务单属于本事业部"),
                _layer("ACL", False, "ACL_DENIED", "当前账号不在这张业务单的授权名单里"),
            ]
        )
    return auth_meta(
        [
            _layer("ABAC", True, "ALLOW", "当前事业部已启用该能力，业务单属于本事业部"),
            _layer("ACL", True, "ALLOW", "当前账号在这张业务单的授权名单里"),
        ]
    )


async def check_department(user, agent_id: str, case_id: str | None) -> dict:
    layers = []
    role = check_department_role(user)
    layers.extend(role["auth_layers"])
    if not role["allowed"]:
        return auth_meta(layers)

    if not agent_id:
        return auth_meta(layers)

    capability = await check_department_capability(user, agent_id)
    if not capability["allowed"]:
        layers.extend(capability["auth_layers"])
        return auth_meta(layers)

    if not case_id:
        layers.extend(capability["auth_layers"])
        return auth_meta(layers)

    resource = await check_department_case(user, agent_id, case_id)
    if not resource["allowed"] and resource["denied_layer"] == "ABAC":
        layers.extend(resource["auth_layers"])
        return auth_meta(layers)

    layers.extend(resource["auth_layers"])
    return auth_meta(layers)


def check_patent_role(user) -> dict:
    if "agent:invoke" not in user.permissions:
        return auth_meta(
            [_layer("RBAC", False, "RBAC_DENIED", "当前账号没有调用 Agent 的权限")]
        )
    return auth_meta([_layer("RBAC", True, "ALLOW", "当前角色具备 agent:invoke")])


async def check_patent_capability(user) -> dict:
    if not await tenant_has_agent(user, "patent-planner"):
        return auth_meta(
            [_layer("ABAC", False, "TENANT_AGENT_DENIED", "当前事业部未启用专利规划")]
        )
    return auth_meta([_layer("ABAC", True, "ALLOW", "当前事业部已启用专利规划")])


async def check_patent(user) -> dict:
    layers = []
    role = check_patent_role(user)
    layers.extend(role["auth_layers"])
    if not role["allowed"]:
        return auth_meta(layers)

    capability = await check_patent_capability(user)
    layers.extend(capability["auth_layers"])
    return auth_meta(layers)


def check_quote_analysis(user) -> dict:
    missing = sorted(QUOTE_ANALYSIS_PERMISSIONS - set(user.permissions))
    if missing:
        return auth_meta(
            [_layer("RBAC", False, "RBAC_DENIED", "缺少 " + "、".join(missing))]
        )
    return auth_meta(
        [
            _layer(
                "RBAC",
                True,
                "ALLOW",
                "当前角色具备报价分析和文件核对所需权限",
            )
        ]
    )
