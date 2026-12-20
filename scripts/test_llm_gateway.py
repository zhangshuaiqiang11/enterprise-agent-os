import os
import time

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI(
    base_url=os.environ["AGENT_LLM_BASE_URL"],
    api_key=os.environ["AGENT_LLM_API_KEY"],
    timeout=60,
    max_retries=0,
)

start = time.perf_counter()

response = client.chat.completions.create(
    model="agent-fast",
    messages=[
        {
            "role": "system",
            "content": "你是知识产权公司的智能客服。",
        },
        {
            "role": "user",
            "content": "请简要解释什么是专利查新。",
        },
    ],
    max_tokens=20000,
)

elapsed = time.perf_counter() - start

print("Model:", response.model)

print("Answer:")
print(response.choices[0].message.content)

print("Latency:", round(elapsed, 3), "s")

if response.usage:
    print("Input tokens:", response.usage.prompt_tokens)
    print("Output tokens:", response.usage.completion_tokens)
    print("Total tokens:", response.usage.total_tokens)

print("Gateway smoke test passed.")
print(
    "Finish reason:",
    response.choices[0].finish_reason,
)
