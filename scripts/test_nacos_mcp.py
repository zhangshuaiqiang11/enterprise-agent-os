import asyncio
import json

import httpx

from packages.registry.ai_registry import (
    NacosAIRegistry,
)


async def main():

    async with httpx.AsyncClient(
        timeout=10,
        trust_env=False,
    ) as client:

        registry = NacosAIRegistry(client)

        result = await registry._get(
            "/nacos/v3/admin/ai/mcp",
            {
                "namespaceId": registry.namespace,
                "mcpName": "ip-business-tools",
                "version": "1.0.0",
            },
        )

        data = result["data"]

        print("Name:", data.get("name"))

        print("Protocol:", data.get("protocol"))

        print("Enabled:", data.get("enabled"))

        print("Version:", data.get("versionDetail"))

        print("Endpoints:")

        print(
            json.dumps(
                data.get("backendEndpoints"),
                ensure_ascii=False,
                indent=2,
            )
        )

        tool_spec = data.get("toolSpec") or {}

        for tool in tool_spec.get("tools", []):

            print(
                "Registered tool:",
                tool.get("name"),
            )


if __name__ == "__main__":
    asyncio.run(main())
