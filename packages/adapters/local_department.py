import httpx

from fastapi import HTTPException

from pydantic import BaseModel, ConfigDict, Field

from packages.adapters.base import AgentAdapter, InvokeRequest, InvokeResult
from packages.department_agents.engine import CaseNotFound, run_job
from packages.services.user_service import Principal


class DepartmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(min_length=3, max_length=64)


class LocalDepartmentAdapter(AgentAdapter):
    def __init__(self, agent_id: str):
        self.agent_id = agent_id

    async def invoke(
        self,
        *,
        client: httpx.AsyncClient,
        user: Principal,
        request: InvokeRequest,
    ) -> InvokeResult:
        from packages.orchestration.chat_auth import check_department

        payload = DepartmentInput.model_validate(request.input)
        auth = await check_department(user, self.agent_id, payload.case_id)
        if not auth["allowed"]:
            reason = next(
                (item["reason"] for item in auth["auth_layers"] if not item["allowed"]),
                None,
            )
            if reason == "RESOURCE_TENANT_DENIED":
                raise CaseNotFound(payload.case_id)
            raise HTTPException(status_code=403, detail="当前操作未获得授权")
        output = run_job(
            agent_id=self.agent_id,
            tenant_id=user.tenant_id,
            case_id=payload.case_id,
        )
        status = "completed" if output["outcome"] == "stopped" else "waiting_input"
        return InvokeResult(
            agent_id=self.agent_id,
            status=status,
            output=output,
            usage={},
        )
