import asyncio
import json
import sys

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

        print("=== Search AgentSpecs ===")

        result = await registry.search_specs("review")

        print(
            json.dumps(
                result,
                indent=2,
                ensure_ascii=False,
            )[:3000]
        )

        if len(sys.argv) < 2:
            return

        name = sys.argv[1]

        version = sys.argv[2] if len(sys.argv) > 2 else None

        print("\n=== AgentSpec Metadata ===")

        raw = await registry.get_raw_spec(
            name=name,
            version=version,
        )

        print("Fields:", sorted(raw.keys()))
        print("Name:", raw.get("name"))
        print("Version:", raw.get("version"))
        print("Namespace:", raw.get("namespaceId"))

        content = raw.get("content")

        print("Content type:", type(content).__name__)

        if isinstance(content, str):
            print("Content length:", len(content))

        if version is None:
            return

        loaded = await registry.load_review_spec(
            name=name,
            version=version,
        )

        print("\n=== Validated AgentSpec ===")

        print(loaded.spec.model_dump_json(indent=2))

        print("Requested version:", loaded.requested_version)
        print("SHA256:", loaded.content_sha256)

        print("\nAgentSpec validation passed.")


if __name__ == "__main__":
    asyncio.run(main())
