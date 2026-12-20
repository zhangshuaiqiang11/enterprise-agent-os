import asyncio
import os

import httpx

from dotenv import load_dotenv

from packages.database.session import SessionLocal

from packages.registry.ai_registry import (
    NacosAIRegistry,
)

from packages.services.user_service import UserService

from packages.tooling.skill_loader import (
    SkillLoader,
    discover_skills,
)

load_dotenv()


async def main():

    async with SessionLocal() as db:

        user = await UserService(db).get_principal("user-002")

    async with httpx.AsyncClient(
        timeout=15,
        trust_env=False,
        follow_redirects=False,
    ) as client:

        registry = NacosAIRegistry(client)

        loader = SkillLoader(registry)

        print("\n=== 1. Skill discovery ===")

        index = discover_skills(
            user,
            "customer-service",
        )

        print(index)

        assert any(item["name"] == "quote-brief" for item in index)

        print("\n=== 2. Dynamic skill loading ===")

        skill = await loader.load(
            user=user,
            agent_id="customer-service",
            name="quote-brief",
            version=os.environ["QUOTE_SKILL_VERSION"],
        )

        print("Skill:", skill["name"])

        print("Version:", skill["version"])

        print("SHA256:", skill["sha256"])

        print(
            "Content length:",
            len(skill["instructions"]),
        )

        print(
            "Content preview:",
            skill["instructions"][:180],
        )

        print("\n=== 3. Skill permission ===")

        review_skills = discover_skills(
            user,
            "secure-review",
        )

        assert review_skills == []

        try:

            await loader.load(
                user=user,
                agent_id="secure-review",
                name="quote-brief",
                version=os.environ["QUOTE_SKILL_VERSION"],
            )

        except PermissionError:

            print("PASS | Unauthorized skill rejected")

        else:

            raise AssertionError("Unauthorized skill was loaded")

        print("\nAll skill tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
