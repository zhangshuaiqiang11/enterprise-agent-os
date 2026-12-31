"""Delegate a managed alias to a fixed, reviewed adapter binding."""
from packages.adapters.base import AgentAdapter

TEMPLATES = {
    "secure-review": ("aegra", "alias-secure-review"),
    "patent-planner": ("http", "alias-patent-planner"),
}


class ManagedAliasAdapter(AgentAdapter):
    def __init__(self, agent_id, delegate):
        self.agent_id = agent_id
        self.delegate = delegate

    async def invoke(self, *, client, user, request):
        result = await self.delegate.invoke(client=client, user=user, request=request)
        return result.model_copy(update={"agent_id": self.agent_id})
