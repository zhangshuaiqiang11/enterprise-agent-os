from collections.abc import Callable, Mapping
from dataclasses import dataclass

from packages.security.policy import Decision, authorize


@dataclass(frozen=True)
class Actor:
    tenant: str
    user: str
    permissions: tuple[str, ...]


@dataclass(frozen=True)
class Task:
    tenant: str
    owner: str
    project: str
    inputs: frozenset[str]
    chain: tuple[str, ...]


@dataclass(frozen=True)
class Asset:
    project: str
    status: str
    readers: frozenset[str]
    key: str


def read_for_task(
    actor: Actor,
    task: Task,
    file_id: str,
    catalog: Mapping[tuple[str, str], Asset],
    load: Callable[[str], bytes],
) -> tuple[Decision, bytes | None]:

    if (actor.tenant, actor.user) != (task.tenant, task.owner):
        return Decision(False, "TASK_OWNER_DENIED"), None

    asset = catalog.get((actor.tenant, file_id))

    if asset is None:
        return Decision(False, "NOT_VISIBLE"), None

    if asset.project != task.project:
        return Decision(False, "PROJECT_DENIED"), None

    if file_id not in task.inputs:
        return Decision(False, "TASK_INPUT_DENIED"), None

    decision = authorize(
        user_permissions=actor.permissions,
        agent_chain=task.chain,
        action="lab:asset:read",
        resource_status=asset.status,
        has_acl=actor.user in asset.readers,
    )

    if not decision.allowed:
        return decision, None

    return decision, load(asset.key)
