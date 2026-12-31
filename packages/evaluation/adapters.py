# =========================================================
# 1. 摄影报价槽位专项评测
# =========================================================


def quote_slot(data):

    from scripts.labs import day03_02 as lab

    state = {
        "question": data["question"],
        "action": data["model_action"],
        "proposed_id": data["model_quote_id"],
    }

    # 调用现有的真实槽位提取节点
    state.update(lab.extract(state))

    # 调用现有的真实参数验证节点
    state.update(lab.validate(state))

    return {
        "extracted_ids": state["ids"],
        "route": state["route"],
        "validated_id": state.get("quote_id"),
    }


# =========================================================
# 2. 摄影报价工作流评测
# =========================================================


def quote_graph(data):

    from scripts.labs import day03_02 as lab

    graph = lab.build_graph()

    state = graph.invoke(
        {
            "question": data["question"],
        }
    )

    return {
        "intent": state["action"],
        "extracted_ids": state["ids"],
        "route": state["route"],
        "status": state["status"],
        "tool_calls": state["tool_calls"],
        "answer": state["answer"],
    }


# =========================================================
# 3. 统一 Adapter 注册中心
# =========================================================

ADAPTERS = {
    "quote_slot": quote_slot,
    "quote_graph": quote_graph,
}

from packages.evaluation.infra_adapters import ADAPTERS as INFRA_ADAPTERS

ADAPTERS.update(INFRA_ADAPTERS)

from packages.evaluation.governance_adapters import (
    ADAPTERS as GOVERNANCE_ADAPTERS,
)

ADAPTERS.update(GOVERNANCE_ADAPTERS)

from packages.evaluation.agent_adapters import (
    ADAPTERS as AGENT_ADAPTERS,
)

ADAPTERS.update(AGENT_ADAPTERS)

from packages.evaluation.rag_adapters import (
    ADAPTERS as RAG_ADAPTERS,
)

ADAPTERS.update(RAG_ADAPTERS)

from packages.evaluation.project_adapters import PROJECT_ADAPTERS

ADAPTERS.update(PROJECT_ADAPTERS)

from packages.evaluation.legacy_compat import LEGACY_ADAPTERS

ADAPTERS.update(LEGACY_ADAPTERS)
