import os
import json
import math
import hashlib

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import asyncpg
import redis.asyncio as redis_async


class MemoryDenied(Exception):
    pass


class MemoryConflict(Exception):
    pass


@dataclass(frozen=True)
class RuntimeIdentity:

    tenant_id: str

    user_id: str

    agent_id: str

    trace_id: str

    task_id: str

    permissions: frozenset[str]


def estimate_tokens(value):

    content = json.dumps(
        value,
        ensure_ascii=False,
        default=str,
    )

    return max(1, math.ceil(len(content) / 4))


def decode_json(value):

    if isinstance(value, str):
        return json.loads(value)

    return value


def memory_item(row):

    return {
        "id": str(row["id"]),
        "scope": row["scope"],
        "namespace": row["namespace"],
        "key": row["memory_key"],
        "value": decode_json(row["value"]),
        "version": row["version"],
        "priority": row["priority"],
        "sensitivity": row["sensitivity"],
        "source_agent_id": row["source_agent_id"],
    }


class MemoryRuntime:

    LUA_VERSIONED_WRITE = """
    local current = redis.call(
        'HGET',
        KEYS[1],
        'version'
    )

    if not current or
       tonumber(ARGV[1]) >= tonumber(current) then

        redis.call(
            'HSET',
            KEYS[1],
            'version',
            ARGV[1],
            'value',
            ARGV[2]
        )

        local ttl = tonumber(ARGV[3])

        if ttl and ttl > 0 then
            redis.call('EXPIRE', KEYS[1], ttl)
        else
            redis.call('PERSIST', KEYS[1])
        end

        return 1
    end

    return 0
    """

    def __init__(self, pool, redis):

        self.pool = pool
        self.redis = redis

    @classmethod
    async def from_env(cls):

        dsn = os.getenv("MEMORY_DATABASE_URL") or os.getenv("DATABASE_URL")

        if not dsn:
            raise RuntimeError("MEMORY_DATABASE_URL or DATABASE_URL is required")

        dsn = dsn.replace("postgresql+asyncpg://", "postgresql://").replace(
            "postgresql+psycopg://", "postgresql://"
        )

        redis_url = os.getenv("MEMORY_REDIS_URL", "redis://127.0.0.1:16379/4")

        pool = await asyncpg.create_pool(
            dsn,
            min_size=1,
            max_size=5,
            command_timeout=15,
        )

        cache = redis_async.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )

        await cache.ping()

        return cls(pool, cache)

    async def close(self):

        await self.pool.close()
        await self.redis.aclose()

    async def audit(
        self,
        conn,
        identity,
        operation,
        scope,
        key,
        allowed,
        reason,
        version=None,
        token_estimate=None,
    ):

        await conn.execute(
            """
            INSERT INTO agent_memory_audit_events (
                tenant_id,
                trace_id,
                task_id,
                actor_user_id,
                agent_id,
                operation,
                scope,
                memory_key,
                allowed,
                reason,
                version,
                token_estimate
            )
            VALUES (
                $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12
            )
            """,
            identity.tenant_id,
            identity.trace_id,
            identity.task_id,
            identity.user_id,
            identity.agent_id,
            operation,
            scope,
            key,
            allowed,
            reason,
            version,
            token_estimate,
        )

    async def put(
        self,
        identity,
        scope,
        namespace,
        key,
        value,
        expected_version=0,
        priority=50,
        sensitivity="internal",
        ttl_seconds=None,
    ):

        if scope not in ("private", "shared"):
            raise ValueError("Invalid memory scope")

        if scope == "private":

            if "memory:private:write" not in identity.permissions:
                raise MemoryDenied("PRIVATE_WRITE_DENIED")

            owner = identity.agent_id

        else:

            if "memory:shared:write" not in identity.permissions:

                async with self.pool.acquire() as conn:

                    await self.audit(
                        conn,
                        identity,
                        "deny",
                        scope,
                        key,
                        False,
                        "SHARED_WRITE_DENIED",
                    )

                raise MemoryDenied("SHARED_WRITE_DENIED")

            owner = None

        if (
            sensitivity in ("confidential", "restricted")
            and "memory:sensitive:write" not in identity.permissions
        ):

            raise MemoryDenied("SENSITIVE_MEMORY_DENIED")

        if not 0 <= priority <= 100:
            raise ValueError("priority must be 0..100")

        expires_at = None

        if ttl_seconds is not None:

            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)

        value_json = json.dumps(
            value,
            ensure_ascii=False,
        )

        conflict = False
        actual_version = 0
        result = None

        async with self.pool.acquire() as conn:

            async with conn.transaction():

                existing = await conn.fetchrow(
                    """
                    SELECT *
                    FROM agent_memory_records
                    WHERE tenant_id = $1
                      AND scope = $2
                      AND owner_agent_id
                          IS NOT DISTINCT FROM $3
                      AND namespace = $4
                      AND memory_key = $5
                    FOR UPDATE
                    """,
                    identity.tenant_id,
                    scope,
                    owner,
                    namespace,
                    key,
                )

                if (existing is not None and existing["sensitivity"] in ("confidential", "restricted")
                        and "memory:sensitive:write" not in identity.permissions):
                    raise MemoryDenied("SENSITIVE_MEMORY_DENIED")

                if existing is None:

                    if expected_version != 0:

                        conflict = True

                    else:

                        result = await conn.fetchrow(
                            """
                            INSERT INTO agent_memory_records (
                                tenant_id,
                                scope,
                                owner_agent_id,
                                namespace,
                                memory_key,
                                value,
                                priority,
                                sensitivity,
                                source_agent_id,
                                source_task_id,
                                source_trace_id,
                                expires_at
                            )
                            VALUES (
                                $1,$2,$3,$4,$5,
                                $6::jsonb,$7,$8,$9,$10,$11,$12
                            )
                            ON CONFLICT ON CONSTRAINT
                                uq_agent_memory_identity
                            DO NOTHING
                            RETURNING *
                            """,
                            identity.tenant_id,
                            scope,
                            owner,
                            namespace,
                            key,
                            value_json,
                            priority,
                            sensitivity,
                            identity.agent_id,
                            identity.task_id,
                            identity.trace_id,
                            expires_at,
                        )

                        if result is None:
                            conflict = True

                else:

                    actual_version = existing["version"]

                    if actual_version != expected_version:

                        conflict = True

                    else:

                        result = await conn.fetchrow(
                            """
                            UPDATE agent_memory_records
                            SET
                                value = $1::jsonb,
                                priority = $2,
                                sensitivity = $3,
                                version = version + 1,
                                source_agent_id = $4,
                                source_task_id = $5,
                                source_trace_id = $6,
                                expires_at = $7,
                                updated_at = NOW(),
                                status = 'active'
                            WHERE id = $8
                              AND version = $9
                            RETURNING *
                            """,
                            value_json,
                            priority,
                            sensitivity,
                            identity.agent_id,
                            identity.task_id,
                            identity.trace_id,
                            expires_at,
                            existing["id"],
                            expected_version,
                        )

                        if result is None:
                            conflict = True

                if conflict:

                    current = await conn.fetchrow(
                        """
                        SELECT version
                        FROM agent_memory_records
                        WHERE tenant_id = $1
                          AND scope = $2
                          AND owner_agent_id
                              IS NOT DISTINCT FROM $3
                          AND namespace = $4
                          AND memory_key = $5
                        """,
                        identity.tenant_id,
                        scope,
                        owner,
                        namespace,
                        key,
                    )

                    actual_version = current["version"] if current else 0

                    await self.audit(
                        conn,
                        identity,
                        "conflict",
                        scope,
                        key,
                        False,
                        "VERSION_CONFLICT",
                        actual_version,
                    )

                else:

                    await self.audit(
                        conn,
                        identity,
                        "write",
                        scope,
                        key,
                        True,
                        "OK",
                        result["version"],
                    )

                    await conn.execute(
                        """
                        INSERT INTO agent_memory_outbox (
                            tenant_id,
                            memory_id,
                            version,
                            event_type
                        )
                        VALUES ($1,$2,$3,'memory.upsert')
                        ON CONFLICT DO NOTHING
                        """,
                        identity.tenant_id,
                        result["id"],
                        result["version"],
                    )

        if conflict:

            raise MemoryConflict(
                f"expected={expected_version}, " f"actual={actual_version}"
            )

        return memory_item(result)

    async def build_context(
        self,
        identity,
        token_budget=2000,
    ):

        shared_allowed = "memory:shared:read" in identity.permissions
        private_allowed = "memory:private:read" in identity.permissions
        sensitive_allowed = "memory:sensitive:read" in identity.permissions

        async with self.pool.acquire() as conn:

            async with conn.transaction():

                rows = await conn.fetch(
                    """
                    SELECT *
                    FROM agent_memory_records
                    WHERE tenant_id = $1
                      AND status = 'active'
                      AND (
                          expires_at IS NULL
                          OR expires_at > NOW()
                      )
                      AND (
                          (
                              scope = 'private'
                              AND owner_agent_id = $2
                              AND $4::boolean = TRUE
                          )
                          OR
                          (
                              scope = 'shared'
                              AND owner_agent_id IS NULL
                              AND $3::boolean = TRUE
                          )
                      )
                      AND (sensitivity IN ('public', 'internal') OR $5::boolean = TRUE)
                    ORDER BY
                        priority DESC,
                        updated_at DESC
                    """,
                    identity.tenant_id,
                    identity.agent_id,
                    shared_allowed,
                    private_allowed,
                    sensitive_allowed,
                )

                shared = []
                private = []

                used_tokens = 0
                omitted = 0

                for row in rows:

                    item = memory_item(row)

                    cost = estimate_tokens(item)

                    if used_tokens + cost > token_budget:

                        omitted += 1

                        await self.audit(
                            conn,
                            identity,
                            "read",
                            row["scope"],
                            row["memory_key"],
                            True,
                            "BUDGET_EXCLUDED",
                            row["version"],
                            cost,
                        )

                        continue

                    used_tokens += cost

                    if row["scope"] == "shared":
                        shared.append(item)
                    else:
                        private.append(item)

                    await self.audit(
                        conn,
                        identity,
                        "read",
                        row["scope"],
                        row["memory_key"],
                        True,
                        "CONTEXT_INCLUDED",
                        row["version"],
                        cost,
                    )

        return {
            "tenant_id": identity.tenant_id,
            "agent_id": identity.agent_id,
            "shared": shared,
            "private": private,
            "tokens_used": used_tokens,
            "token_budget": token_budget,
            "omitted_count": omitted,
        }

    async def handoff_envelope(
        self,
        identity,
        target_agent,
        business_payload,
        token_budget=1000,
    ):

        packet = await self.build_context(
            identity,
            token_budget,
        )

        return {
            "tenant_id": identity.tenant_id,
            "trace_id": identity.trace_id,
            "task_id": identity.task_id,
            "from_agent": identity.agent_id,
            "to_agent": target_agent,
            "business_payload": business_payload,
            # 只传递共享记忆
            "shared_facts": packet["shared"],
            # 不传递发送方私有记忆
            "private_memory_forwarded": False,
            "token_budget": token_budget,
        }

    def cache_key(
        self,
        tenant_id,
        scope,
        owner,
        namespace,
        key,
    ):

        raw = json.dumps([tenant_id, scope, owner, namespace, key],
                         ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(raw.encode()).hexdigest()
        return "agent-memory:v2:" + digest

    async def sync_cache_record(self, tenant_id, memory_id):
        """Reconcile one authoritative row, including an evicted/cold cache.

        Serialize cache updates against DB mutations and other dispatchers. Never
        publish an earlier snapshot after a concurrent update/revocation.
        This is an internal maintenance operation, not a caller-facing read API.
        """
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """SELECT * FROM agent_memory_records
                       WHERE tenant_id = $1 AND id = $2::text::uuid FOR UPDATE""",
                    tenant_id, str(memory_id),
                )
                if row is None:
                    return None
                key = self.cache_key(row["tenant_id"], row["scope"], row["owner_agent_id"],
                                     row["namespace"], row["memory_key"])
                ttl = -1
                if row["expires_at"]:
                    ttl = max(0, int((row["expires_at"] - datetime.now(timezone.utc)).total_seconds()))
                if row["status"] != "active" or ttl == 0:
                    await self.redis.delete(key)
                    return None
                await self.redis.eval(self.LUA_VERSIONED_WRITE, 1, key, str(row["version"]),
                                      json.dumps(decode_json(row["value"]), ensure_ascii=False), str(ttl))
                value = await self.redis.hget(key, "version")
                return int(value) if value is not None else None

    async def dispatch_outbox_once(
        self,
        limit=50,
        *,
        tenant_id=None,
    ):

        async with self.pool.acquire() as conn:

            async with conn.transaction():

                events = await conn.fetch(
                    """
                    WITH picked AS (
                        SELECT event_id
                        FROM agent_memory_outbox
                        WHERE processed_at IS NULL
                          AND (
                            $2::text IS NULL
                            OR tenant_id = $2
                          )
                          AND (
                              claimed_at IS NULL
                              OR claimed_at <
                                  NOW() - INTERVAL '2 minutes'
                          )
                        ORDER BY created_at
                        LIMIT $1
                        FOR UPDATE SKIP LOCKED
                    )
                    UPDATE agent_memory_outbox o
                    SET
                        claimed_at = NOW(),
                        attempts = attempts + 1
                    FROM picked
                    WHERE o.event_id = picked.event_id
                    RETURNING o.event_id, o.memory_id, o.tenant_id
                    """,
                    limit,
                    tenant_id,
                )

        processed = 0

        for event in events:

            try:

                await self.sync_cache_record(event["tenant_id"], event["memory_id"])

                async with self.pool.acquire() as conn:

                    await conn.execute(
                        """
                        UPDATE agent_memory_outbox
                        SET
                            processed_at = NOW(),
                            claimed_at = NULL,
                            last_error = NULL
                        WHERE event_id = $1
                        """,
                        event["event_id"],
                    )

                processed += 1

            except Exception as exc:

                async with self.pool.acquire() as conn:

                    await conn.execute(
                        """
                        UPDATE agent_memory_outbox
                        SET
                            claimed_at = NULL,
                            last_error = $2
                        WHERE event_id = $1 AND processed_at IS NULL
                        """,
                        event["event_id"],
                        type(exc).__name__,
                    )

        return processed

    async def cache_version(
        self,
        tenant_id,
        scope,
        owner,
        namespace,
        key,
    ):

        cache_key = self.cache_key(
            tenant_id,
            scope,
            owner,
            namespace,
            key,
        )

        version = await self.redis.hget(
            cache_key,
            "version",
        )

        return int(version) if version else None

    async def audit_for_trace(
        self,
        tenant_id,
        trace_id,
        limit=100,
    ):

        async with self.pool.acquire() as conn:

            rows = await conn.fetch(
                """
                SELECT
                    created_at,
                    agent_id,
                    operation,
                    scope,
                    memory_key,
                    allowed,
                    reason,
                    version,
                    token_estimate
                FROM agent_memory_audit_events
                WHERE tenant_id = $1
                  AND trace_id = $2
                ORDER BY created_at
                LIMIT $3
                """,
                tenant_id,
                trace_id,
                limit,
            )

        return [dict(row) for row in rows]
