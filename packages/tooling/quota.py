"""Redis fixed-window admission shared across app instances; fail closed."""
import hashlib
import os
import time

import redis.asyncio as redis

from packages.tooling.quota_policy import search_limits, studio_limits

# All keys checked/incremented atomically. Common hash-tag keeps Redis Cluster slots aligned.
_LUA = """
for i=1,#KEYS do
  if tonumber(redis.call('GET',KEYS[i]) or '0') >= tonumber(ARGV[i]) then return 0 end
end
for i=1,#KEYS do
  local n=redis.call('INCR',KEYS[i])
  if n==1 then redis.call('EXPIRE',KEYS[i],tonumber(ARGV[#KEYS+i])) end
end
return 1
"""


def quota_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


async def acquire_public_search(tenant_id: str, user_id: str) -> bool:
    window = int(time.time() // 60)
    prefix = f"agent-os:quota:{{public-search}}:{window}"
    limits = await search_limits(tenant_id, user_id)
    # Admission, not billed requests; failures also consume quota.
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        allowed = await client.eval(
            _LUA, 3, prefix + ":global",
            prefix + ":tenant:" + quota_digest(tenant_id),
            prefix + ":user:" + quota_digest(tenant_id + ":" + user_id),
            limits.global_minute, limits.tenant_minute, limits.user_minute, 120, 120, 120,
        )
    return bool(allowed)


async def acquire_studio_model(tenant_id: str, user_id: str) -> bool:
    """Atomic per-minute and daily request budget for authenticated Studio LLM calls."""
    now = int(time.time())
    prefix = "agent-os:quota:{studio-model}"
    dimensions = (":global", ":tenant:" + quota_digest(tenant_id), ":user:" + quota_digest(tenant_id + ":" + user_id))
    keys = [prefix + ":minute:" + str(now // 60) + dim for dim in dimensions]
    keys += [prefix + ":day:" + str(now // 86400) + dim for dim in dimensions]
    limits = await studio_limits(tenant_id, user_id)
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        allowed = await client.eval(
            _LUA, len(keys), *keys,
            limits.global_minute, limits.tenant_minute, limits.user_minute,
            limits.global_daily, limits.tenant_daily, limits.user_daily,
            120, 120, 120, 172800, 172800, 172800,
        )
    return bool(allowed)


async def read_studio_usage(tenant_id: str, user_id: str) -> dict[str, int]:
    now = int(time.time())
    prefix = "agent-os:quota:{studio-model}"
    minute = str(now // 60)
    day = str(now // 86400)
    keys = {
        "global_minute": f"{prefix}:minute:{minute}:global",
        "tenant_minute": f"{prefix}:minute:{minute}:tenant:{quota_digest(tenant_id)}",
        "user_minute": f"{prefix}:minute:{minute}:user:{quota_digest(tenant_id + ':' + user_id)}",
        "global_daily": f"{prefix}:day:{day}:global",
        "tenant_daily": f"{prefix}:day:{day}:tenant:{quota_digest(tenant_id)}",
        "user_daily": f"{prefix}:day:{day}:user:{quota_digest(tenant_id + ':' + user_id)}",
    }
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        values = await client.mget(*keys.values())
    return {name: int(value or 0) for name, value in zip(keys, values)}


async def read_search_usage(tenant_id: str, user_id: str) -> dict[str, int]:
    window = int(time.time() // 60)
    prefix = f"agent-os:quota:{{public-search}}:{window}"
    keys = {
        "global_minute": prefix + ":global",
        "tenant_minute": prefix + ":tenant:" + quota_digest(tenant_id),
        "user_minute": prefix + ":user:" + quota_digest(tenant_id + ":" + user_id),
    }
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        values = await client.mget(*keys.values())
    return {name: int(value or 0) for name, value in zip(keys, values)}


async def reset_user_studio_usage(tenant_id: str, user_id: str) -> None:
    """只清当前用户这一分钟和当天的计数，不动租户和全局窗口。"""
    now = int(time.time())
    prefix = "agent-os:quota:{studio-model}"
    user_hash = quota_digest(tenant_id + ":" + user_id)
    keys = [
        f"{prefix}:minute:{now // 60}:user:{user_hash}",
        f"{prefix}:day:{now // 86400}:user:{user_hash}",
    ]
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        await client.delete(*keys)
