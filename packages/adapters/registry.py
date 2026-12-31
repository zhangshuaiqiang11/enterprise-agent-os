from dataclasses import dataclass
from packages.adapters.managed_alias import TEMPLATES, ManagedAliasAdapter

from packages.adapters.base import AgentAdapter

from packages.adapters.aegra_review import (
    AegraReviewAdapter,
)

from packages.adapters.http_patent import (
    HttpPatentAdapter,
)

import re

from packages.adapters.configured_review import (
    ConfiguredReviewAdapter,
)

from packages.adapters.local_department import (
    LocalDepartmentAdapter,
)

from packages.department_agents.catalog import (
    DEPARTMENT_IDS,
)

from packages.registry.ai_registry import (
    NacosAIRegistry,
)


@dataclass(frozen=True)
class AdapterBinding:

    agent_id: str

    protocol: str

    adapter: AgentAdapter

    required_permissions: frozenset[str]


BINDINGS = {
    "aegra-secure-review": AdapterBinding(
        agent_id="secure-review",
        protocol="aegra",
        adapter=AegraReviewAdapter(console_entry=True),
        required_permissions=frozenset(
            {
                "agent:invoke",
                "review:read",
                "review:approve",
            }
        ),
    ),
    "http-patent-planner": AdapterBinding(
        agent_id="patent-planner",
        protocol="http",
        adapter=HttpPatentAdapter(),
        required_permissions=frozenset(
            {
                "agent:invoke",
            }
        ),
    ),
}


def resolve_binding(
    agent_id: str,
    protocol: str,
    binding: str,
    *,
    version: str,
    registry: NacosAIRegistry,
) -> AdapterBinding | None:

    required = get_required_permissions(
        agent_id,
        protocol,
        binding,
    )

    if required is None:
        return None

    for template_id, (template_protocol, alias_binding) in TEMPLATES.items():
        if protocol == template_protocol and binding == alias_binding and re.fullmatch(r"managed-[0-9a-f]{32}", agent_id):
            original = BINDINGS["aegra-secure-review" if template_id == "secure-review" else "http-patent-planner"]
            return AdapterBinding(agent_id, protocol, ManagedAliasAdapter(agent_id, original.adapter), original.required_permissions)

    if is_review_template(
        agent_id,
        protocol,
        binding,
    ):

        return AdapterBinding(
            agent_id=agent_id,
            protocol=protocol,
            adapter=ConfiguredReviewAdapter(
                agent_id=agent_id,
                version=version,
                registry=registry,
            ),
            required_permissions=required,
        )

    if is_department_template(
        agent_id,
        protocol,
        binding,
    ):
        return AdapterBinding(
            agent_id=agent_id,
            protocol=protocol,
            adapter=LocalDepartmentAdapter(agent_id),
            required_permissions=required,
        )

    return BINDINGS.get(binding)


REVIEW_TEMPLATE_PERMISSIONS = frozenset(
    {
        "agent:invoke",
        "review:read",
        "review:approve",
    }
)

DEPARTMENT_PERMISSIONS = frozenset(
    {
        "agent:invoke",
        "dept:run",
    }
)


def is_department_template(
    agent_id: str,
    protocol: str,
    binding: str,
) -> bool:

    return (
        protocol == "local"
        and binding == "local-department-v1"
        and agent_id in DEPARTMENT_IDS
    )


def is_review_template(
    agent_id: str,
    protocol: str,
    binding: str,
) -> bool:

    return (
        protocol == "aegra"
        and binding == "aegra-review-v1"
        and len(agent_id) <= 64
        and re.fullmatch(
            r"review-[a-z0-9-]+",
            agent_id,
        )
        is not None
    )


def get_required_permissions(
    agent_id: str,
    protocol: str,
    binding: str,
) -> frozenset[str] | None:

    for template_id, (template_protocol, alias_binding) in TEMPLATES.items():
        if protocol == template_protocol and binding == alias_binding and re.fullmatch(r"managed-[0-9a-f]{32}", agent_id):
            return BINDINGS["aegra-secure-review" if template_id == "secure-review" else "http-patent-planner"].required_permissions

    if is_review_template(
        agent_id,
        protocol,
        binding,
    ):
        return REVIEW_TEMPLATE_PERMISSIONS

    if is_department_template(
        agent_id,
        protocol,
        binding,
    ):
        return DEPARTMENT_PERMISSIONS

    original = BINDINGS.get(binding)

    if original is None:
        return None

    if original.agent_id != agent_id:
        return None

    if original.protocol != protocol:
        return None

    return original.required_permissions
