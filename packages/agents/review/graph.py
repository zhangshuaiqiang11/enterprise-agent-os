import os
from typing import TypedDict
from uuid import uuid4

import psycopg

from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt


# 外部允许提交的参数
class ReviewInput(TypedDict):
    case_id: str


# Agent 内部运行状态
class ReviewState(ReviewInput, total=False):
    draft_id: str
    draft: str
    phase: str
    decision: str


# 节点1：生成草稿
def prepare_draft(state: ReviewState):

    draft_id = str(uuid4())

    print(f"[prepare_draft] 创建草稿: {draft_id}", flush=True)

    return {
        "draft_id": draft_id,
        "draft": ("您好，您的专利查新材料已经收到，" "顾问将在完成核验后联系您。"),
        "phase": "pending_approval",
    }


# 节点2：等待人工审批
def review(state: ReviewState):

    print(f"[review] 进入审批节点: {state['draft_id']}", flush=True)

    decision = interrupt(
        {
            "type": "email_approval",
            "draft_id": state["draft_id"],
            "draft": state["draft"],
            "options": ["approve", "reject"],
        }
    )

    if decision not in ("approve", "reject"):
        raise ValueError("非法审批结果")

    return {"decision": decision}


# 节点3：持久化审批决定
async def record_decision(state: ReviewState):

    async with await psycopg.AsyncConnection.connect(
        os.environ["DATABASE_URL"], connect_timeout=5
    ) as conn:

        await conn.execute(
            """
            INSERT INTO lab09_review_decisions
                (draft_id, case_id, decision)
            VALUES (%s, %s, %s)
            ON CONFLICT (draft_id) DO NOTHING
            """,
            (state["draft_id"], state["case_id"], state["decision"]),
        )

        cursor = await conn.execute(
            """
            SELECT decision
            FROM lab09_review_decisions
            WHERE draft_id = %s
            """,
            (state["draft_id"],),
        )

        row = await cursor.fetchone()

        if not row or row[0] != state["decision"]:
            raise ValueError("审批决定冲突")

    print(f"[record_decision] 审批结果: {row[0]}", flush=True)

    return {"phase": ("approved" if row[0] == "approve" else "rejected")}


# 工作流编排
builder = StateGraph(ReviewState, input_schema=ReviewInput)

builder.add_node("prepare_draft", prepare_draft)
builder.add_node("review", review)
builder.add_node("record_decision", record_decision)

builder.add_edge(START, "prepare_draft")
builder.add_edge("prepare_draft", "review")
builder.add_edge("review", "record_decision")
builder.add_edge("record_decision", END)

graph = builder.compile()
