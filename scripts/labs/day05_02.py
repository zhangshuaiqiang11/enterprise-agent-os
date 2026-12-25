import asyncio
import json

from uuid import uuid4

from packages.storage.asset_gate import read_for_task
from packages.sandbox.opensandbox_runtime import (
    CommandTimedOut,
    run_board,
)

from scripts.labs.day05_01 import (
    BOARD,
    CATALOG,
    EDITOR,
    SAMPLE,
    TASK,
)


async def print_event(kind: str, **fields):
    print(
        json.dumps(
            {"event": kind, **fields},
            ensure_ascii=False,
        )
    )


async def execute(
    actor,
    file_id: str,
    run_id: str,
    emit,
    slow: bool = False,
) -> int:

    reads = []

    def load(key):
        reads.append(key)

        return {
            BOARD.key: SAMPLE,
        }[key]

    decision, data = read_for_task(
        actor,
        TASK,
        file_id,
        CATALOG,
        load,
    )

    await emit(
        "file.check",
        reason=decision.reason,
        reads=len(reads),
    )

    if not decision.allowed:
        raise PermissionError(decision.reason)

    if data is None:
        raise RuntimeError("MISSING_DATA")

    return await run_board(
        data=data,
        run_id=run_id,
        emit=emit,
        slow=slow,
    )


async def main():

    print("CASE 1 | 第三集正常执行")

    shots = await execute(
        EDITOR,
        "ep03",
        uuid4().hex,
        print_event,
    )

    assert shots == 3

    print("PASS | shots =", shots)

    print("CASE 2 | 第二集未授权")

    try:
        await execute(
            EDITOR,
            "ep02",
            uuid4().hex,
            print_event,
        )

    except PermissionError as exc:
        assert str(exc) == "TASK_INPUT_DENIED"
        print("PASS | 未授权请求未创建沙箱")

    else:
        raise AssertionError("应当拒绝")

    print("CASE 3 | 程序执行超时")

    try:
        await execute(
            EDITOR,
            "ep03",
            uuid4().hex,
            print_event,
            slow=True,
        )

    except CommandTimedOut as exc:
        print("PASS | 捕获超时", str(exc))

    else:
        raise AssertionError("应当触发超时")


if __name__ == "__main__":
    asyncio.run(main())
