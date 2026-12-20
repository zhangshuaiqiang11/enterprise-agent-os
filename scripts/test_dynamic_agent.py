import os
import time

from dotenv import load_dotenv
from openai import OpenAI

from packages.registry.nacos import NacosConfigClient
from packages.registry.schemas import AgentSpec

load_dotenv()

# 1. 从配置中心读取 Agent 配置

registry = NacosConfigClient()

try:
    config = registry.get_config("customer-service.json")
finally:
    registry.close()

# 2. 校验配置结构

spec = AgentSpec.model_validate_json(config["content"])

if not spec.enabled:
    raise RuntimeError("Agent is disabled")

print("Agent:", spec.name)
print("Version:", spec.version)
print("Config MD5:", config["md5"])
print("Model:", spec.model.name)

# 3. 初始化模型客户端

client = OpenAI(
    base_url=os.environ["AGENT_LLM_BASE_URL"],
    api_key=os.environ["AGENT_LLM_API_KEY"],
    timeout=spec.runtime.timeout_seconds,
    max_retries=0,
)

# 4. 根据动态配置执行模型请求

start = time.perf_counter()

response = client.chat.completions.create(
    model=spec.model.name,
    temperature=spec.model.temperature,
    max_tokens=spec.model.max_tokens,
    messages=[
        {
            "role": "system",
            "content": spec.prompt.system,
        },
        {
            "role": "user",
            "content": "什么是专利查新？",
        },
    ],
)

elapsed = time.perf_counter() - start

print("Answer:", response.choices[0].message.content)
print("Finish reason:", response.choices[0].finish_reason)
print("Latency:", round(elapsed, 3), "s")

if response.usage:
    print("Total tokens:", response.usage.total_tokens)
