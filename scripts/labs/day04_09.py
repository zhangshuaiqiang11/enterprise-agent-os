import asyncio
import uuid

from packages.memory.runtime import (
    MemoryRuntime,
    RuntimeIdentity,
    decode_json,
)

from packages.memory.governance import MemoryGovernance


async def seed_policy(
    runtime,
    tenant,
    namespace,
    agent,
    source_type,
    authority_rank,
    auto_promote=False,
):

    async with runtime.pool.acquire() as conn:

        await conn.execute(
            """
            INSERT INTO agent_memory_authority_policies (
                tenant_id,
                namespace,
                allowed_agent_id,
                source_type,
                authority_rank,
                auto_approve,
                auto_promote_higher,
                requires_evidence,
                min_confidence,
                enabled
            )
            VALUES (
                $1,$2,$3,$4,$5,
                TRUE,$6,TRUE,0.800,TRUE
            )
            ON CONFLICT ON CONSTRAINT
                uq_memory_authority_policy
            DO UPDATE SET
                authority_rank = EXCLUDED.authority_rank,
                auto_approve = EXCLUDED.auto_approve,
                auto_promote_higher =
                    EXCLUDED.auto_promote_higher,
                enabled = TRUE,
                updated_at = NOW()
            """,
            tenant,
            namespace,
            agent,
            source_type,
            authority_rank,
            auto_promote,
        )


def make_identity(
    tenant,
    agent,
    trace,
    task,
    permissions,
):

    return RuntimeIdentity(
        tenant_id=tenant,
        user_id="lab-user",
        agent_id=agent,
        trace_id=trace,
        task_id=task,
        permissions=frozenset(permissions),
    )


async def read_memory(
    runtime,
    tenant,
    namespace,
    key,
):

    async with runtime.pool.acquire() as conn:

        row = await conn.fetchrow(
            """
            SELECT *
            FROM agent_memory_records
            WHERE tenant_id = $1
              AND scope = 'shared'
              AND namespace = $2
              AND memory_key = $3
            """,
            tenant,
            namespace,
            key,
        )

    return row


async def main():

    runtime = await MemoryRuntime.from_env()

    governance = MemoryGovernance(runtime)

    tenant = "day04-09-" + uuid.uuid4().hex[:8]

    trace = str(uuid.uuid4())

    write_permissions = {
        "memory:shared:read",
        "memory:shared:write",
    }

    hr = make_identity(
        tenant,
        "hr-agent",
        trace,
        "hr-task-001",
        write_permissions,
    )

    it = make_identity(
        tenant,
        "it-agent",
        trace,
        "it-task-001",
        write_permissions,
    )

    security = make_identity(
        tenant,
        "it-security-agent",
        trace,
        "security-task-001",
        write_permissions,
    )

    reviewer = make_identity(
        tenant,
        "memory-governance",
        trace,
        "review-task-001",
        {
            "memory:conflict:resolve",
            "memory:admin:expire",
        },
    )

    try:

        print("\n01. 注册 Authority Policies")

        await seed_policy(
            runtime,
            tenant,
            "device",
            "hr-agent",
            "hr_policy_registry",
            50,
        )

        await seed_policy(
            runtime,
            tenant,
            "device",
            "it-agent",
            "it_asset_registry",
            50,
        )

        await seed_policy(
            runtime,
            tenant,
            "device",
            "it-security-agent",
            "it_security_baseline",
            90,
            auto_promote=True,
        )

        print("PASS authority policies")

        print("\n02. HR Agent 写入初始事实")

        hr_result = await governance.submit_candidate(
            identity=hr,
            scope="shared",
            namespace="device",
            key="device_policy",
            value={
                "design_ram_gb": 32,
            },
            source_type="hr_policy_registry",
            source_ref="policy://hr/device",
            evidence=[
                {
                    "document_id": "hr-policy-001",
                    "document_version": "2026.01",
                }
            ],
            confidence=0.95,
        )

        assert hr_result["status"] == "active"

        print("PASS HR initial memory")

        print("\n03. IT Agent 提交冲突事实")

        it_result = await governance.submit_candidate(
            identity=it,
            scope="shared",
            namespace="device",
            key="device_policy",
            value={
                "design_ram_gb": 64,
            },
            source_type="it_asset_registry",
            source_ref="policy://it/asset",
            evidence=[
                {
                    "document_id": "it-policy-002",
                    "document_version": "2026.02",
                }
            ],
            confidence=0.96,
        )

        assert it_result["status"] == "conflict_open"

        conflict_id = it_result["conflict_id"]

        print("PASS conflict detected:", conflict_id)

        print("\n04. 检查冲突期间正式记忆")

        current = await read_memory(
            runtime,
            tenant,
            "device",
            "device_policy",
        )

        assert decode_json(current["value"]) == {"design_ram_gb": 32}

        print("PASS current memory remains 32GB")

        print("\n05. 人工审批接受 IT 候选事实")

        resolved = await governance.resolve_conflict(
            identity=reviewer,
            conflict_id=conflict_id,
            decision="accept_candidate",
            reason=("经设备资产管理规范原文核验，" "IT 版本为当前有效标准。"),
        )

        assert resolved["status"] == "resolved"

        current = await read_memory(
            runtime,
            tenant,
            "device",
            "device_policy",
        )

        assert decode_json(current["value"]) == {"design_ram_gb": 64}

        assert current["version"] == 2

        print("PASS human resolution v2")

        print("\n06. Security Agent 提交更高权威事实")

        security_result = await governance.submit_candidate(
            identity=security,
            scope="shared",
            namespace="device",
            key="device_policy",
            value={
                "design_ram_gb": 96,
            },
            source_type="it_security_baseline",
            source_ref="policy://security/device",
            evidence=[
                {
                    "document_id": "security-policy-003",
                    "document_version": "2026.03",
                }
            ],
            confidence=0.99,
        )

        assert security_result["status"] == "auto_promoted"

        current = await read_memory(
            runtime,
            tenant,
            "device",
            "device_policy",
        )

        assert decode_json(current["value"]) == {"design_ram_gb": 96}

        assert current["version"] == 3

        print("PASS automatic authority promotion v3")

        print("\n07. 检查历史版本")

        async with runtime.pool.acquire() as conn:

            history_count = await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM agent_memory_history
                WHERE memory_id = $1
                """,
                current["id"],
            )

        assert history_count == 2

        print("PASS history versions:", history_count)

        print("\n08. 创建有 TTL 的临时记忆")

        temporary = await governance.submit_candidate(
            identity=hr,
            scope="shared",
            namespace="device",
            key="temporary_rule",
            value={
                "temporary": True,
            },
            source_type="hr_policy_registry",
            evidence=[
                {
                    "document_id": "temporary-001",
                }
            ],
            confidence=0.90,
            ttl_seconds=1,
        )

        assert temporary["status"] == "active"

        await asyncio.sleep(1.2)

        expired_count = await governance.expire_due(reviewer)

        assert expired_count == 1

        print("PASS TTL expiration:", expired_count)

        print("\n09. 同步 Redis 缓存")

        for _ in range(10):

            processed = await runtime.dispatch_outbox_once(limit=100)

            if processed == 0:
                break

        cache_version = await runtime.cache_version(
            tenant,
            "shared",
            None,
            "device",
            "device_policy",
        )

        assert cache_version == 3

        print("PASS Redis version:", cache_version)

        print("\n10. 检查过期记忆")

        expired = await read_memory(
            runtime,
            tenant,
            "device",
            "temporary_rule",
        )

        assert expired["status"] == "deleted"

        print("PASS expired memory marked deleted")

        print("\n11. 检查冲突记录")

        async with runtime.pool.acquire() as conn:

            conflict = await conn.fetchrow(
                """
                SELECT *
                FROM agent_memory_conflicts
                WHERE conflict_id = $1
                """,
                conflict_id,
            )

        assert conflict["status"] == "resolved"

        assert conflict["resolution_strategy"] == "human_accept_candidate"

        print("PASS conflict resolution audit")

        print("\n12. 检查 Trace 审计链路")

        events = await runtime.audit_for_trace(
            tenant,
            trace,
        )

        for event in events:

            print(
                event["operation"],
                event["agent_id"],
                event["memory_key"],
                event["reason"],
            )

        assert len(events) >= 5

        print("PASS trace audit:", len(events))

        print("\n" + "=" * 55)
        print("DAY04-09 ALL TESTS PASSED")
        print("Trace ID:", trace)
        print("=" * 55)

    finally:

        await runtime.close()


if __name__ == "__main__":

    asyncio.run(main())
