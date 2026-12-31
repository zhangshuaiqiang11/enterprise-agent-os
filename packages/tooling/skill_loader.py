from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from packages.registry.ai_registry import (
    NacosAIRegistry,
    RegistryError,
)

from packages.services.user_service import Principal

from packages.tooling.policy import allowed_skills
from packages.orchestration.chat_progress import progress_step

SKILL_CATALOG = {
    "quote-brief": {
        "description": ("根据报价单生成客户可见的标准答复"),
        "trusted_file": (
            Path(__file__).resolve().parents[2] / "skills" / "quote-brief" / "SKILL.md"
        ),
    },
}


def discover_skills(
    user: Principal,
    agent_id: str,
):

    permitted = allowed_skills(
        user,
        agent_id,
    )

    return [
        {
            "name": name,
            "description": metadata["description"],
        }
        for name, metadata in SKILL_CATALOG.items()
        if name in permitted
    ]


class SkillLoader:

    def __init__(
        self,
        registry: NacosAIRegistry,
    ):

        self.registry = registry

    async def load(
        self,
        *,
        user: Principal,
        agent_id: str,
        name: str,
        version: str,
    ) -> dict:

        permitted = allowed_skills(
            user,
            agent_id,
        )

        if name not in permitted:
            raise PermissionError("SKILL_PERMISSION_DENIED")

        if name not in SKILL_CATALOG:
            raise PermissionError("SKILL_NOT_REGISTERED")

        if not version:
            raise ValueError("Explicit skill version required")

        with progress_step("config", "读取 Skill 配置"):
            token = await self.registry._get_token()

            url = f"{self.registry.base_url}" "/nacos/v3/client/ai/skills"

            buffer = bytearray()

            async with self.registry.client.stream(
                "GET",
                url,
                params={
                    "namespaceId": self.registry.namespace,
                    "name": name,
                    "version": version,
                },
                headers={
                    "Authorization": f"Bearer {token}",
                },
                timeout=10,
            ) as response:

                if response.status_code != 200:

                    raise RegistryError(f"Skill download HTTP " f"{response.status_code}")

                async for chunk in response.aiter_bytes():

                    buffer.extend(chunk)

                    if len(buffer) > 1024 * 1024:

                        raise ValueError("Skill package too large")

            with ZipFile(BytesIO(buffer)) as archive:

                entries = [entry for entry in archive.infolist() if not entry.is_dir()]

                if len(entries) != 1:

                    raise ValueError("Unexpected skill package contents")

                entry = entries[0]

                allowed_paths = {
                    "SKILL.md",
                    f"{name}/SKILL.md",
                }

                if entry.filename not in allowed_paths:

                    raise ValueError("Unexpected skill file path")

                if entry.file_size > 64 * 1024:

                    raise ValueError("Skill content too large")

                content = archive.read(entry)

            digest = sha256(content).hexdigest()

            trusted_path = SKILL_CATALOG[name]["trusted_file"]

            trusted_digest = sha256(trusted_path.read_bytes()).hexdigest()

            if digest != trusted_digest:

                raise ValueError("Skill content digest mismatch")

            return {
                "name": name,
                "version": version,
                "sha256": digest,
                "instructions": content.decode("utf-8"),
            }
