import asyncio
import json
import uuid

from packages.memory.runtime import (
    MemoryRuntime,
    RuntimeIdentity,
    MemoryConflict,
)

PERMISSIONS = frozenset(
    {
        "memory:private:read",
        "memory:private:write",
        "memory:shared:read",
        "memory:shared:write",
    }
)


def identity(
    tenant,
    agent,
    trace,
    task,
):

    return RuntimeIdentity(
        tenant_id=tenant,
        user_id="lab-user",
        agent_id=agent,
        trace_id=trace,
        task_id=task,
        permissions=PERMISSIONS,
    )


async def main():

    memory = await MemoryRuntime.from_env()

    trace = str(uuid.uuid4())

    tenant = "shenzhen-lab-" + uuid.uuid4().hex[:8]

    hr = identity(
        tenant,
        "hr-agent",
        trace,
        "task-hr-001",
    )

    device = identity(
        tenant,
        "device-agent",
        trace,
        "task-device-001",
    )

    it = identity(
        tenant,
        "it-agent",
        trace,
        "task-it-001",
    )

    shanghai = identity(
        "shanghai-lab",
        "it-agent",
        trace,
        "task-shanghai-001",
    )

    try:

        print("\n01. 写入企业共享记忆")

        shared = await memory.put(
            hr,
            scope="shared",
            namespace="device",
            key="device_policy",
            value={
                "design_ram_gb": 32,
                "loan_ram_gb": 16,
            },
            expected_version=0,
            priority=90,
        )

        assert shared["version"] == 1

        print("PASS shared memory v1")

        print("\n02. 写入 Device 私有记忆")

        private = await memory.put(
            device,
            scope="private",
            namespace="vendor",
            key="supplier_api_note",
            value={
                "retry_limit": 3,
                "special_handling": "供应商接口需要租户专属认证",
            },
            expected_version=0,
            priority=70,
        )

        assert private["scope"] == "private"

        print("PASS private memory")

        print("\n03. Device 读取自己的上下文")

        device_context = await memory.build_context(
            device,
            token_budget=2000,
        )

        assert len(device_context["shared"]) == 1
        assert len(device_context["private"]) == 1

        print("PASS shared + private")

        print("\n04. IT 读取自己的上下文")

        it_context = await memory.build_context(
            it,
            token_budget=2000,
        )

        assert len(it_context["shared"]) == 1

        assert all(item["key"] != "supplier_api_note" for item in it_context["private"])

        print("PASS IT cannot read Device private memory")

        print("\n05. 测试 A2A 记忆隔离")

        envelope = await memory.handoff_envelope(
            device,
            "it-agent",
            {
                "ticket_id": "ticket-001",
                "requested_ram": 32,
            },
        )

        envelope_json = json.dumps(
            envelope,
            ensure_ascii=False,
        )

        assert "supplier_api_note" not in envelope_json
        assert envelope["private_memory_forwarded"] is False

        print("PASS private memory excluded from handoff")

        print("\n06. 测试跨租户隔离")

        shanghai_context = await memory.build_context(
            shanghai,
            token_budget=2000,
        )

        assert len(shanghai_context["shared"]) == 0
        assert len(shanghai_context["private"]) == 0

        print("PASS cross-tenant isolation")

        print("\n07. 测试版本冲突")

        try:

            await memory.put(
                it,
                scope="shared",
                namespace="device",
                key="device_policy",
                value={
                    "design_ram_gb": 64,
                },
                expected_version=0,
            )

            raise AssertionError("Expected MemoryConflict")

        except MemoryConflict:

            print("PASS stale version rejected")

        print("\n08. 正常更新共享记忆")

        updated = await memory.put(
            hr,
            scope="shared",
            namespace="device",
            key="device_policy",
            value={
                "design_ram_gb": 64,
                "loan_ram_gb": 16,
            },
            expected_version=1,
            priority=90,
        )

        assert updated["version"] == 2

        print("PASS shared memory v2")

        print("\n09. Outbox 同步 Redis")

        processed = await memory.dispatch_outbox_once()

        cache_version = await memory.cache_version(
            tenant,
            "shared",
            None,
            "device",
            "device_policy",
        )

        assert cache_version == 2

        print(
            "PASS Redis version:",
            cache_version,
            "processed:",
            processed,
        )

        print("\n10. 测试 Token Budget")

        limited = await memory.build_context(
            it,
            token_budget=1,
        )

        assert limited["omitted_count"] > 0

        print(
            "PASS budget",
            limited["tokens_used"],
            "/",
            limited["token_budget"],
        )

        print("\n11. 模拟 Runtime 重建")

        await memory.close()

        memory = await MemoryRuntime.from_env()

        restored = await memory.build_context(
            hr,
            token_budget=2000,
        )

        current = next(
            item for item in restored["shared"] if item["key"] == "device_policy"
        )

        assert current["version"] == 2

        assert current["value"]["design_ram_gb"] == 64

        print("PASS PostgreSQL persistence")

        print("\n12. 检查记忆审计事件")

        events = await memory.audit_for_trace(
            tenant,
            trace,
        )

        assert len(events) >= 5

        for event in events:

            print(
                event["operation"],
                event["agent_id"],
                event["scope"],
                event["memory_key"],
                event["reason"],
            )

        print(
            "\nPASS audit events:",
            len(events),
        )

        print("\n" + "=" * 55)
        print("DAY04-08 ALL TESTS PASSED")
        print("Trace ID:", trace)
        print("=" * 55)

    finally:

        await memory.close()


if __name__ == "__main__":

    asyncio.run(main())
