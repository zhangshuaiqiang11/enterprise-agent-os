import os
import asyncio
import time

from dotenv import load_dotenv
from langgraph_sdk import get_client

load_dotenv()


async def main():

    client = get_client(url=os.environ["AGENT_SERVER_URL"])

    # 1. 创建会话
    thread = await client.threads.create()
    thread_id = thread["thread_id"]

    start = time.perf_counter()

    # 2. 创建异步执行任务
    run = await client.runs.create(
        thread_id=thread_id,
        assistant_id="customer-service",
        input={"messages": [{"role": "user", "content": "请用两句话介绍专利查新。"}]},
        metadata={"lab": "lesson-08"},
    )

    run_id = run["run_id"]

    print("Thread ID:", thread_id)
    print("Run ID:", run_id)

    # 3. 等待执行结束
    try:
        await client.runs.join(thread_id=thread_id, run_id=run_id)
    except Exception as exc:
        print("Join error:", type(exc).__name__)

    # 4. 查询真实运行状态
    result = await client.runs.get(thread_id=thread_id, run_id=run_id)

    print("Run status:", result["status"])

    elapsed = time.perf_counter() - start

    print("E2E latency:", round(elapsed, 3), "s")

    # 5. 查询工作流状态
    if result["status"] == "success":

        state = await client.threads.get_state(thread_id)

        values = state["values"]

        print("Config version:", values.get("config_version"))

        print("Config MD5:", values.get("config_md5"))


if __name__ == "__main__":
    asyncio.run(main())
