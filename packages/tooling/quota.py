"""Redis fixed-window admission shared across app instances; fail closed."""
import hashlib
import os
import time

import redis.asyncio as redis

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


async def acquire_public_search(tenant_id: str, user_id: str) -> bool:
    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()[:32]
    window = int(time.time() // 60)
    prefix = f"agent-os:quota:{{public-search}}:{window}"
    # Admission, not billed requests; failures also consume quota.
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        allowed = await client.eval(_LUA, 3, prefix + ":global",
            prefix + ":tenant:" + digest(tenant_id), prefix + ":user:" + digest(tenant_id + ":" + user_id),
            60, 30, 6, 120, 120, 120)
    return bool(allowed)

async def acquire_studio_model(tenant_id: str, user_id: str) -> bool:
    """Atomic per-minute and daily request budget for authenticated Studio LLM calls."""
    def digest(value):
        return hashlib.sha256(value.encode()).hexdigest()[:32]
    now = int(time.time())
    prefix = "agent-os:quota:{studio-model}"
    dimensions = (":global", ":tenant:" + digest(tenant_id), ":user:" + digest(tenant_id + ":" + user_id))
    keys = [prefix + ":minute:" + str(now // 60) + dim for dim in dimensions]
    keys += [prefix + ":day:" + str(now // 86400) + dim for dim in dimensions]
    async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
        allowed = await client.eval(_LUA, len(keys), *keys,
            24, 18, 12, 600, 360, 120, 120, 120, 120, 172800, 172800, 172800)
    return bool(allowed)
