import os
import asyncio

from dotenv import load_dotenv

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage

from langgraph.graph import (
    StateGraph,
    MessagesState,
    START,
    END,
)

from packages.registry.nacos import NacosConfigClient
from packages.registry.schemas import AgentSpec
from opentelemetry import trace
from packages.governance.model_limits import deepseek_options

load_dotenv()


tracer = trace.get_tracer("enterprise-agent-os.customer-service")


# 1. 定义 Agent State
class AgentState(MessagesState):

    agent_spec: dict
    config_version: str
    config_md5: str


# 2. 同步读取 Nacos 配置
def fetch_spec():

    registry = NacosConfigClient()

    try:
        config = registry.get_config("customer-service.json")

        spec = AgentSpec.model_validate_json(config["content"])

        if not spec.enabled:
            raise RuntimeError("Agent is disabled")

        return {
            "agent_spec": spec.model_dump(mode="json"),
            "config_version": spec.version,
            "config_md5": config["md5"],
        }

    finally:
        registry.close()


# 3. 配置加载节点
async def load_spec(state: AgentState):

    with tracer.start_as_current_span("nacos.fetch_agent_spec") as span:

        span.set_attribute("agent.id", "customer-service")

        config = await asyncio.to_thread(fetch_spec)

        span.set_attribute("agent.config.version", config["config_version"])

        span.set_attribute("agent.config.md5", config["config_md5"])

        return config


# 4. 模型调用节点
async def call_model(state: AgentState):

    spec = AgentSpec.model_validate(state["agent_spec"])
    messages = [SystemMessage(content=spec.prompt.system), *state["messages"]]

    model = ChatOpenAI(
        model=spec.model.name,
        base_url=os.environ["AGENT_LLM_BASE_URL"],
        api_key=os.environ["AGENT_LLM_API_KEY"],
        temperature=spec.model.temperature,
        **deepseek_options(
            spec.model.name,
            [{"content": str(message.content)} for message in messages],
            requested=spec.model.max_tokens,
        ),
        timeout=spec.runtime.timeout_seconds,
        max_retries=0,
    )

    response = await model.ainvoke(messages)

    return {"messages": [response]}


# 5. 构建工作流
builder = StateGraph(AgentState)

builder.add_node("load_spec", load_spec)
builder.add_node("call_model", call_model)

builder.add_edge(START, "load_spec")
builder.add_edge("load_spec", "call_model")
builder.add_edge("call_model", END)

# 6. 编译工作流
graph = builder.compile()
