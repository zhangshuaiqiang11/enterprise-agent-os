import hashlib
import json

from dataclasses import dataclass


@dataclass(frozen=True)
class RolloutDecision:

    version: str

    bucket: int

    channel: str


def calculate_bucket(
    *,
    tenant_id: str,
    user_id: str,
    agent_id: str,
    salt: str = "agent-rollout-v1",
) -> int:

    payload = json.dumps(
        [
            salt,
            tenant_id,
            user_id,
            agent_id,
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    )

    digest = hashlib.sha256(payload.encode("utf-8")).digest()

    number = int.from_bytes(
        digest[:8],
        byteorder="big",
    )

    return number % 10000


def choose_version(
    *,
    tenant_id: str,
    user_id: str,
    agent_id: str,
    stable_version: str,
    candidate_version: str | None,
    canary_percent: int,
) -> RolloutDecision:

    if not stable_version:
        raise ValueError("Stable version required")

    if not 0 <= canary_percent <= 100:
        raise ValueError("Invalid canary percentage")

    if canary_percent > 0:

        if not candidate_version:
            raise ValueError("Candidate version required")

        if candidate_version == stable_version:
            raise ValueError("Candidate must differ from stable")

    bucket = calculate_bucket(
        tenant_id=tenant_id,
        user_id=user_id,
        agent_id=agent_id,
    )

    if candidate_version and bucket < canary_percent * 100:

        return RolloutDecision(
            version=candidate_version,
            bucket=bucket,
            channel="canary",
        )

    return RolloutDecision(
        version=stable_version,
        bucket=bucket,
        channel="stable",
    )
