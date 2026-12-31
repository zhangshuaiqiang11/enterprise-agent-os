from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from packages.services.user_service import Principal

AGENT_TOOLS = {
    "public-research": {"public_web_search", "public_repository_search", "public_encyclopedia_search"},
    "customer-service": {
        "get_quote",
    },
    "pricing-agent": {
        "get_quote",
        "get_internal_cost",
    },
    "secure-review": {
        "get_case_review",
    },
}


TOOL_PERMISSIONS = {
    "public_web_search": {"web:search"},
    "public_repository_search": {"web:search"},
    "public_encyclopedia_search": {"web:search"},
    "get_quote": {
        "quote:read",
    },
    "get_internal_cost": {
        "quote:read",
        "quote:cost",
    },
    "get_case_review": {
        "review:read",
    },
}


def allowed_tools(
    user: Principal,
    agent_id: str,
) -> set[str]:

    if "agent:invoke" not in user.permissions:
        return set()

    agent_tools = AGENT_TOOLS.get(
        agent_id,
        set(),
    )

    user_permissions = set(user.permissions)

    return {
        tool
        for tool in agent_tools
        if TOOL_PERMISSIONS[tool].issubset(user_permissions)
    }


def allowed_skills(
    user: Principal,
    agent_id: str,
) -> set[str]:

    tools = allowed_tools(
        user,
        agent_id,
    )

    if "get_quote" in tools:
        return {"quote-brief"}

    return set()
