import os

from typing import Literal
from uuid import UUID

import httpx
from fastapi import BackgroundTasks

from apps.admin_api.routers.studio import reviewed

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
)

from pydantic import BaseModel, ConfigDict

from sqlalchemy import select, text

from packages.database.models import ReviewTask
from packages.database.session import SessionLocal

from packages.security.auth import get_current_user
from packages.security.runtime_token import create_runtime_token

from packages.services.agent_service import AgentService
from packages.services.user_service import Principal

router = APIRouter(
    prefix="/api/v1/ops",
    tags=["Agent Operations"],
)


class DecisionRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]


def runtime_url() -> str:

    return os.environ["AGENT_SERVER_URL"].rstrip("/")


async def get_reviewer(
    user: Principal = Depends(get_current_user),
) -> Principal:

    required = {
        "agent:invoke",
        "review:read",
        "review:approve",
    }

    if not required.issubset(user.permissions):

        raise HTTPException(
            status_code=403,
            detail="无审批权限",
        )

    agents = await AgentService().discover(user=user)

    if not any(item["id"] == "secure-review" for item in agents):

        raise HTTPException(
            status_code=403,
            detail="审批助手未授权或已停用",
        )

    return user


async def runtime_request(
    client: httpx.AsyncClient,
    user: Principal,
    method: str,
    path: str,
    body: dict | None = None,
):

    token = create_runtime_token(user)

    try:

        response = await client.request(
            method=method,
            url=f"{runtime_url()}{path}",
            headers={
                "Authorization": f"Bearer {token}",
            },
            json=body,
            timeout=30,
        )

        if response.status_code == 404:

            raise HTTPException(
                status_code=404,
                detail="任务不存在或无权访问",
            )

        if response.status_code == 403:

            raise HTTPException(
                status_code=403,
                detail="运行权限不足",
            )

        if response.status_code == 409:
            raise HTTPException(
                status_code=409,
                detail="工作流状态冲突，请刷新后查看",
            )
        response.raise_for_status()

        data = response.json()

        if isinstance(data, dict) and "__error__" in data:

            raise HTTPException(
                status_code=502,
                detail="工作流执行失败",
            )

        return data

    except httpx.TimeoutException:

        raise HTTPException(
            status_code=504,
            detail="Agent Runtime 响应超时",
        ) from None

    except (
        httpx.HTTPError,
        ValueError,
    ):

        raise HTTPException(
            status_code=502,
            detail="Agent Runtime 服务异常",
        ) from None


@router.get("/reviews")
async def list_pending_reviews(
    request: Request,
    user: Principal = Depends(get_reviewer),
    review_id: str | None = None,
):

    client = request.app.state.agent_http

    threads = await runtime_request(
        client,
        user,
        "POST",
        "/threads/search",
        {
            "status": "interrupted",
            "metadata": {
                "business_type": "ip_review",
                "entry": "secure-review",
                **({"review_id": review_id} if review_id else {}),
            },
            "limit": 50,
        },
    )

    if not isinstance(threads, list):

        raise HTTPException(
            status_code=502,
            detail="工作流列表格式异常",
        )

    candidates = []
    target_review_id = review_id

    for thread in threads:

        metadata = thread.get("metadata") or {}

        review_id = metadata.get("review_id")

        if (
            metadata.get("business_type") != "ip_review"
            or metadata.get("entry") != "secure-review"
            or not isinstance(review_id, str)
            or (target_review_id and target_review_id != review_id)
        ):
            continue

        candidates.append(
            {
                "thread_id": thread["thread_id"],
                "review_id": review_id,
                "created_at": thread.get("created_at"),
            }
        )

    review_ids = {item["review_id"] for item in candidates}

    if not review_ids:

        return {
            "total": 0,
            "items": [],
        }

    async with SessionLocal() as db:

        statement = select(
            ReviewTask.id,
            ReviewTask.title,
        ).where(
            ReviewTask.tenant_id == user.tenant_id,
            ReviewTask.id.in_(review_ids),
        )

        rows = (await db.execute(statement)).all()

        titles = {row.id: row.title for row in rows}

    items = [
        {
            **item,
            "title": titles[item["review_id"]],
            "status": "waiting_approval",
        }
        for item in candidates
        if item["review_id"] in titles
    ]

    return {
        "total": len(items),
        "items": items,
    }


@router.post("/reviews/{thread_id}/decision")
async def submit_decision(
    thread_id: UUID,
    body: DecisionRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    user: Principal = Depends(get_reviewer),
):
    client = request.app.state.agent_http

    # 1. 查询 Thread，同时由 Runtime 执行访问权限校验
    thread = await runtime_request(
        client,
        user,
        "GET",
        f"/threads/{thread_id}",
    )

    metadata = thread.get("metadata") or {}

    # 2. 校验业务类型和 Agent 来源
    if (
        metadata.get("business_type") != "ip_review"
        or metadata.get("entry") != "secure-review"
    ):
        raise HTTPException(
            status_code=404,
            detail="审批任务不存在",
        )

    # 3. 开启数据库事务
    async with SessionLocal.begin() as db:

        # 4. 构建租户级工作流锁
        lock_key = f"review:{user.tenant_id}:{thread_id}"

        # 5. 尝试获取事务级咨询锁
        acquired = await db.scalar(
            text("""
                SELECT pg_try_advisory_xact_lock(
                    hashtextextended(:key, 0)
                )
                """),
            {"key": lock_key},
        )

        # 6. 同一工作流已有请求正在处理
        if not acquired:
            raise HTTPException(
                status_code=409,
                detail="审批正在处理中",
            )

        # 7. 获取锁之后，重新读取最新工作流状态
        state = await runtime_request(
            client,
            user,
            "GET",
            f"/threads/{thread_id}/state",
        )

        values = state.get("values") or {}

        # 8. 校验工作流是否仍然处于待审批状态
        if (
            "human_review" not in (state.get("next") or [])
            or values.get("phase") != "waiting_approval"
        ):
            raise HTTPException(
                status_code=409,
                detail="任务已处理或状态已变化",
            )

        review_id = values.get("review_id")

        # 9. 校验业务数据与工作流数据的一致性
        if not review_id or review_id != metadata.get("review_id"):
            raise HTTPException(
                status_code=409,
                detail="业务任务与工作流状态不一致",
            )

        # 10. 校验业务资源与租户归属
        record = await db.scalar(
            select(ReviewTask.id).where(
                ReviewTask.id == review_id,
                ReviewTask.tenant_id == user.tenant_id,
            )
        )

        if record is None:
            raise HTTPException(
                status_code=404,
                detail="审批资源不存在",
            )

        # 11. 持有锁的状态下恢复工作流
        result = await runtime_request(
            client,
            user,
            "POST",
            f"/threads/{thread_id}/runs/wait",
            {
                "assistant_id": "secure-review",
                "command": {
                    "resume": body.decision,
                },
                "if_not_exists": "reject",
            },
        )

        # 12. 校验最终执行结果
        if (
            result.get("phase") != "completed"
            or result.get("decision") != body.decision
            or result.get("reviewed_by") != user.user_id
            or result.get("review_id") != review_id
        ):
            raise HTTPException(
                status_code=502,
                detail="审批结果未通过校验",
            )

        background_tasks.add_task(
            reviewed,
            user,
            thread_id,
            result["decision"],
        )

        # 13. 返回结果，退出事务时自动释放锁
        return {
            "review_id": review_id,
            "thread_id": str(thread_id),
            "decision": result["decision"],
            "reviewed_by": result["reviewed_by"],
            "status": "completed",
        }
