import logging

from typing import TypedDict

from langchain_core.runnables import RunnableConfig

from langgraph.graph import StateGraph, START, END
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from sqlalchemy import select

from packages.database.models import ReviewTask
from packages.database.session import SessionLocal
from packages.services.user_service import UserService

logger = logging.getLogger(__name__)


class ReviewInput(TypedDict):
    review_id: str


class ReviewState(TypedDict, total=False):
    review_id: str
    phase: str
    decision: str
    reviewed_by: str
    language: str


class ReviewContext(TypedDict, total=False):
    language: str
    channel: str


def get_authenticated_user(
    config: RunnableConfig,
) -> dict:

    user = config.get("configurable", {}).get("langgraph_auth_user")

    if not user or not getattr(user, "identity", None):
        raise PermissionError("Authenticated runtime user required")

    return user


async def check_review_access(
    config: RunnableConfig,
    review_id: str,
):

    user = get_authenticated_user(config)

    async with SessionLocal() as db:

        tenant_id, separator, user_id = user.identity.partition(":")

        if not separator or not tenant_id or not user_id:
            raise PermissionError("Invalid runtime identity")

        principal = await UserService(db).get_principal(user_id)

        expected_identity = f"{principal.tenant_id}:" f"{principal.user_id}"

        if expected_identity != user.identity:
            raise PermissionError("Identity mismatch")

        required_permissions = {
            "agent:invoke",
            "review:read",
            "review:approve",
        }

        if not required_permissions.issubset(principal.permissions):
            raise PermissionError("Review permission denied")

        statement = select(ReviewTask.id).where(
            ReviewTask.id == review_id,
            ReviewTask.tenant_id == principal.tenant_id,
        )

        result = await db.execute(statement)

        if result.scalar_one_or_none() is None:
            raise PermissionError("Review task unavailable")

        return principal


async def prepare_review(
    state: ReviewState,
    config: RunnableConfig,
    runtime: Runtime[ReviewContext],
) -> dict:

    principal = await check_review_access(
        config,
        state["review_id"],
    )

    context = runtime.context or {}

    language = context.get("language", "zh-CN")

    if language not in {"zh-CN", "en-US"}:
        language = "zh-CN"

    logger.info(
        "Prepare review user=%s tenant=%s review=%s",
        principal.user_id,
        principal.tenant_id,
        state["review_id"],
    )

    return {
        "phase": "waiting_approval",
        "language": language,
    }


async def human_review(
    state: ReviewState,
    config: RunnableConfig,
) -> dict:

    decision = interrupt(
        {
            "review_id": state["review_id"],
            "message": (
                "请确认是否批准该任务"
                if state["language"] == "zh-CN"
                else "Approve this task?"
            ),
            "options": ["approve", "reject"],
        }
    )

    if decision not in ("approve", "reject"):
        raise ValueError("Invalid review decision")

    principal = await check_review_access(
        config,
        state["review_id"],
    )

    logger.info(
        "Review completed user=%s review=%s decision=%s",
        principal.user_id,
        state["review_id"],
        decision,
    )

    return {
        "decision": decision,
        "reviewed_by": principal.user_id,
        "phase": "completed",
    }


builder = StateGraph(
    ReviewState,
    input_schema=ReviewInput,
    context_schema=ReviewContext,
)

builder.add_node(
    "prepare_review",
    prepare_review,
)

builder.add_node(
    "human_review",
    human_review,
)

builder.add_edge(START, "prepare_review")
builder.add_edge("prepare_review", "human_review")
builder.add_edge("human_review", END)


graph = builder.compile()
