import os
import sys
import time
import asyncio

from dotenv import load_dotenv
from langgraph_sdk import get_client

load_dotenv()


async def main():

    client = get_client(url=os.environ["AGENT_SERVER_URL"])

    # 已有 thread_id 时继续旧会话
    if len(sys.argv) > 1:

        thread_id = sys.argv[1]

        previous = await client.threads.get_state(thread_id)

        print("Existing messages:", len(previous["values"]["messages"]))

        question = "你还记得我的名字吗？"

    else:

        thread = await client.threads.create()

        thread_id = thread["thread_id"]

        question = "我叫张帅强，请记住我的名字。" "并简要介绍专利查新。"

    print("Thread ID:", thread_id)

    start = time.perf_counter()

    result = await client.runs.wait(
        thread_id=thread_id,
        assistant_id="customer-service",
        input={
            "messages": [
                {
                    "role": "user",
                    "content": question,
                }
            ]
        },
    )

    print("Result:", result)

    state = await client.threads.get_state(thread_id)

    values = state["values"]

    print("Config version:", values["config_version"])
    print("Config MD5:", values["config_md5"])
    print("Messages:", len(values["messages"]))

    print("Run latency:", round(time.perf_counter() - start, 3), "s")


if __name__ == "__main__":
    asyncio.run(main())
