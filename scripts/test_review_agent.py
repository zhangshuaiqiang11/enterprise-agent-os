import os
import argparse
import asyncio

from dotenv import load_dotenv
from langgraph_sdk import get_client

load_dotenv()


async def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("action", choices=["start", "inspect", "approve", "reject"])

    parser.add_argument("thread_id", nargs="?")

    args = parser.parse_args()

    client = get_client(url=os.environ["AGENT_SERVER_URL"])

    if args.action == "start":

        thread = await client.threads.create()

        thread_id = thread["thread_id"]

        print("Thread ID:", thread_id)

        await client.runs.wait(
            thread_id=thread_id,
            assistant_id="review-agent",
            input={"case_id": "TEST-009"},
        )

    else:

        if not args.thread_id:
            parser.error("请提供 Thread ID")

        thread_id = args.thread_id

        previous = await client.threads.get_state(thread_id)

        if args.action in ("approve", "reject"):

            if "review" not in previous["next"]:
                print("当前任务不处于待审批状态")
                print(previous["values"])
                return

            await client.runs.wait(
                thread_id=thread_id,
                assistant_id="review-agent",
                command={"resume": args.action},
            )

    state = await client.threads.get_state(thread_id)

    print("=" * 60)

    print("Thread ID:", thread_id)

    print("State:", state["values"])

    print("Next nodes:", state["next"])

    print("Interrupts:", state.get("interrupts", []))

    checkpoint = state.get("checkpoint") or {}

    print(
        "Checkpoint ID:", checkpoint.get("checkpoint_id") or state.get("checkpoint_id")
    )


if __name__ == "__main__":
    asyncio.run(main())
