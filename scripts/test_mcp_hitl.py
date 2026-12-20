import asyncio

from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from langgraph.graph import (
    StateGraph,
    START,
    END,
)

from langgraph.types import (
    Command,
    interrupt,
)


class QuoteState(TypedDict, total=False):

    quote_id: str

    action_id: str

    draft: str

    decision: str

    status: str


async def prepare_draft(
    state: QuoteState,
):

    return {
        "action_id": str(uuid4()),
        "draft": (f"报价单 {state['quote_id']} " "的客户答复草稿"),
        "status": "waiting_approval",
    }


async def approval_gate(
    state: QuoteState,
):

    decision = interrupt(
        {
            "action": "send_quote",
            "quote_id": state["quote_id"],
            "action_id": state["action_id"],
            "draft": state["draft"],
        }
    )

    if decision not in {
        "approve",
        "reject",
    }:

        raise ValueError("Invalid approval decision")

    return {
        "decision": decision,
        "status": ("approved_for_preview" if decision == "approve" else "rejected"),
    }


builder = StateGraph(QuoteState)

builder.add_node(
    "prepare_draft",
    prepare_draft,
)

builder.add_node(
    "approval_gate",
    approval_gate,
)

builder.add_edge(
    START,
    "prepare_draft",
)

builder.add_edge(
    "prepare_draft",
    "approval_gate",
)

builder.add_edge(
    "approval_gate",
    END,
)

graph = builder.compile(checkpointer=InMemorySaver())


async def main():

    config = {
        "configurable": {
            "thread_id": str(uuid4()),
        }
    }

    result = await graph.ainvoke(
        {"quote_id": "quote-001"},
        config=config,
    )

    print("\nInterrupt:")

    print(result["__interrupt__"])

    decision = await asyncio.to_thread(
        input,
        "\n请输入 approve 或 reject：",
    )

    result = await graph.ainvoke(
        Command(resume=decision.strip()),
        config=config,
    )

    print("\nResult:")

    print(result)

    print("\n本实验不会实际发送客户邮件。")


if __name__ == "__main__":
    asyncio.run(main())
