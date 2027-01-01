"""Bounded end-to-end load test using an approved read-only capability plan."""
import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import time
import httpx
from scripts.platform_drill import target_url
from packages.governance.workflows import Plan, layers


async def run(base, token, plan, count, concurrency):
    sem = asyncio.Semaphore(concurrency)
    headers = {"Authorization": "Bearer " + token}
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=15,
                                 follow_redirects=False, trust_env=False) as client:
        async def one():
            async with sem:
                start = time.perf_counter()
                try:
                    response = await client.post("/api/v1/platform/runs", json=plan)
                    response.raise_for_status()
                    rid = response.json()["id"]
                    async with asyncio.timeout(180):
                        while True:
                            await asyncio.sleep(1)
                            result = await client.get("/api/v1/platform/runs/" + rid)
                            result.raise_for_status()
                            status = result.json()["status"]
                            if status in {"completed", "failed", "cancelled"}:
                                break
                    ok = status == "completed"
                except (httpx.HTTPError, ValueError, KeyError, TimeoutError):
                    ok = False
                return ok, (time.perf_counter()-start)*1000
        rows = await asyncio.gather(*(one() for _ in range(count)))
    times = sorted(ms for _,ms in rows)
    return {"jobs": count, "completed": sum(ok for ok,_ in rows), "concurrency": concurrency,
            "p50_ms": round(times[math.ceil(count*.5)-1],1), "p95_ms": round(times[math.ceil(count*.95)-1],1)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--target", required=True)
    p.add_argument("--confirm-target", required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--count", type=int, default=2)
    p.add_argument("--concurrency", type=int, default=1)
    args = p.parse_args()
    if not 1 <= args.count <= 20 or not 1 <= args.concurrency <= 4:
        p.error("count 范围 1–20，concurrency 范围 1–4")
    token = os.getenv("PLATFORM_DRILL_TOKEN")
    if not token:
        p.error("需要通过环境变量提供测试账号令牌")
    from urllib.parse import urlsplit
    if args.confirm_target != urlsplit(args.target).hostname:
        p.error("请明确确认目标主机")
    try:
        base = target_url(args.target, args.confirm_target)
        plan = Plan.model_validate_json(args.plan.read_text())
        layers(plan)
    except ValueError as exc:
        p.error(str(exc))
    result = asyncio.run(run(base, token, plan.model_dump(), args.count, args.concurrency))
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["completed"] == result["jobs"] else 1)


if __name__ == "__main__":
    main()
