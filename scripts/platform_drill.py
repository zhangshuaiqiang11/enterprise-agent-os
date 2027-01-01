"""Bounded read-only load probe. Never inject faults into a live service."""
import argparse
import asyncio
import json
import math
import os
import time
from urllib.parse import urlsplit
import httpx


def target_url(raw, confirm):
    u = urlsplit(raw)
    if u.scheme not in {"http", "https"} or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in {"", "/"}:
        raise ValueError("目标必须是无凭据、无路径的 HTTP(S) 地址")
    local = u.hostname in {"localhost", "127.0.0.1", "::1"}
    allowed = set(filter(None, os.getenv("PLATFORM_DRILL_ALLOWED_HOSTS", "").split(",")))
    if not local and (u.hostname not in allowed or confirm != u.hostname or u.scheme != "https"):
        raise ValueError("远端需要 HTTPS、服务端主机白名单及 --confirm-target")
    return raw.rstrip("/")


async def probe(base, path, count, concurrency, token):
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
        async def one():
            async with sem:
                start = time.perf_counter()
                try:
                    r = await client.get(base + path, headers={"Authorization": "Bearer " + token} if token else {})
                    ok = 200 <= r.status_code < 300
                except httpx.HTTPError:
                    ok = False
                return ok, (time.perf_counter()-start)*1000
        results = await asyncio.gather(*(one() for _ in range(count)))
    times = sorted(t for _,t in results)
    return {"requests": count, "success": sum(ok for ok,_ in results), "concurrency": concurrency,
            "p50_ms": round(times[math.ceil(count*.5)-1], 1), "p95_ms": round(times[math.ceil(count*.95)-1], 1)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--target", required=True)
    p.add_argument("--confirm-target", default="")
    p.add_argument("--path", choices=["/health", "/ready", "/api/v1/platform/models"], default="/ready")
    p.add_argument("--count", type=int, default=20)
    p.add_argument("--concurrency", type=int, default=4)
    args = p.parse_args()
    if not 1 <= args.count <= 500 or not 1 <= args.concurrency <= 20:
        p.error("count 范围 1–500，concurrency 范围 1–20")
    try:
        base = target_url(args.target, args.confirm_target)
    except ValueError as e:
        p.error(str(e))
    token = os.getenv("PLATFORM_DRILL_TOKEN", "")
    result = asyncio.run(probe(base, args.path, args.count, args.concurrency, token))
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["success"] == result["requests"] else 1)


if __name__ == "__main__":
    main()
