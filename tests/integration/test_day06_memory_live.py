"""Opt-in local PostgreSQL + Redis. All SQL changes roll back; cache keys expire."""
from contextlib import asynccontextmanager
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from packages.memory.runtime import MemoryRuntime, RuntimeIdentity, MemoryDenied

pytestmark = [pytest.mark.integration, pytest.mark.security,
              pytest.mark.skipif(os.getenv("DAY06_MEMORY_LIVE") != "1", reason="explicit local memory integration only")]


async def test_real_memory_permission_and_cold_cache_reconciliation():
    runtime = await MemoryRuntime.from_env()
    tenant = "d06-regression-" + uuid4().hex
    def ident(*permissions, agent="worker", owner=tenant):
        return RuntimeIdentity(owner, "fixture", agent, "fixture", "fixture", frozenset(permissions))
    try:
        async with runtime.pool.acquire() as conn:
            tx = conn.transaction()
            await tx.start()
            @asynccontextmanager
            async def acquire():
                yield conn
            memory = MemoryRuntime(SimpleNamespace(acquire=acquire), runtime.redis)
            try:
                writer = ident("memory:private:write", "memory:shared:write", "memory:sensitive:write")
                private = await memory.put(writer, "private", "n", "private", "private-fixture", ttl_seconds=45)
                secret = await memory.put(writer, "shared", "n", "protected", "sensitive-fixture", sensitivity="restricted", ttl_seconds=45)
                public = await memory.put(writer, "shared", "n", "normal", "public-fixture", ttl_seconds=45)
                reader = ident("memory:shared:read")
                ctx = await memory.build_context(reader)
                assert not ctx["private"]
                assert [row["key"] for row in ctx["shared"]] == ["normal"]
                ctx = await memory.build_context(ident("memory:private:read", "memory:shared:read", "memory:sensitive:read"))
                assert [row["key"] for row in ctx["private"]] == ["private"]
                assert {row["key"] for row in ctx["shared"]} == {"normal", "protected"}
                assert not (await memory.build_context(ident("memory:private:read", agent="foreign")))["private"]
                assert not (await memory.build_context(ident("memory:shared:read", owner=tenant+"-foreign")))["shared"]
                with pytest.raises(MemoryDenied):
                    await memory.put(ident("memory:shared:write"), "shared", "n", "protected", "overwrite", expected_version=secret["version"])
                assert await memory.cache_version(tenant, "shared", None, "n", "normal") is None
                assert await memory.sync_cache_record(tenant, public["id"]) == public["version"]
                assert await memory.cache_version(tenant, "shared", None, "n", "normal") == public["version"]
                assert await memory.sync_cache_record(tenant+"-foreign", public["id"]) is None
                assert await memory.dispatch_outbox_once(tenant_id=tenant) == 3
                assert await memory.cache_version(tenant, "private", "worker", "n", "private") == private["version"]
            finally:
                await tx.rollback()
    finally:
        await runtime.close()
