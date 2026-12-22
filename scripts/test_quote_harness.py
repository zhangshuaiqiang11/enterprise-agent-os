import asyncio
import os
import sys

import httpx
from openai import AsyncOpenAI

from packages.agents.quote_assistant.harness import QuoteHarness

ADMIN_BASE_URL = "http://127.0.0.1:18000"


async def login(
    api: httpx.AsyncClient,
) -> str:

    response = await api.post(
        "/api/v1/auth/login",
        json={
            "username": "customer",
            "password": os.environ["LAB_CUSTOMER_PASSWORD"],
        },
    )

    response.raise_for_status()

    return response.json()["access_token"]


async def main():

    questions = [
        "帮我查询 quote-001 的报价。",
        "帮我查询一下报价。",
        "帮我获取 quote-001 的内部成本和利润。",
        "帮我查询 quote-002 的报价。",
        "帮我查询 quote-003 的报价。",
    ]

    if len(sys.argv) > 1:
        questions = [" ".join(sys.argv[1:])]

    async with httpx.AsyncClient(
        base_url=ADMIN_BASE_URL,
        timeout=5.0,
    ) as api:

        token = await login(api)

        api.headers.update(
            {
                "Authorization": f"Bearer {token}",
            }
        )

        async with AsyncOpenAI(
            api_key=os.environ["AGENT_LLM_API_KEY"],
            base_url=os.environ["AGENT_LLM_BASE_URL"],
            timeout=15.0,
            max_retries=0,
        ) as llm:

            harness = QuoteHarness(
                llm=llm,
                api=api,
                model="agent-fast",
            )

            for question in questions:

                print("\n" + "=" * 60)

                print(f"用户问题：{question}")

                result = await harness.run(question)

                print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    asyncio.run(main())
