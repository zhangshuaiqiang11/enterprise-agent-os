import asyncio
import time

from sqlalchemy import text

from sqlalchemy.exc import TimeoutError

from packages.database.session import (
    engine,
    SessionLocal,
)


async def worker(index: int):

    start = time.perf_counter()

    try:

        async with SessionLocal() as session:

            result = await session.execute(text("SELECT pg_backend_pid()"))

            pid = result.scalar_one()

            acquired = time.perf_counter() - start

            print(
                f"Task={index:02d} " f"PID={pid} " f"Wait={acquired:.3f}s", flush=True
            )

            # 仅限本地实验，模拟数据库耗时操作
            await session.execute(text("SELECT pg_sleep(3)"))

    except TimeoutError:

        print(f"Task={index:02d} pool timeout")


async def main():

    start = time.perf_counter()

    print("Before:", engine.pool.status())

    tasks = [asyncio.create_task(worker(i)) for i in range(1, 21)]

    try:

        await asyncio.sleep(1)

        print("During:", engine.pool.status())

        await asyncio.gather(*tasks)

        print("After:", engine.pool.status())

        print("Total:", round(time.perf_counter() - start, 3), "s")

    finally:

        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
