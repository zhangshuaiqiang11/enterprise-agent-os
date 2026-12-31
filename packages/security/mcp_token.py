import os

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt

from dotenv import load_dotenv

from packages.services.user_service import Principal

from packages.tooling.policy import allowed_tools

load_dotenv()


SECRET_KEY = os.environ["MCP_JWT_SECRET_KEY"]

RESOURCE_URL = os.environ["MCP_RESOURCE_URL"]

ISSUER_URL = os.environ["MCP_ISSUER_URL"]

ALGORITHM = "HS256"


if len(SECRET_KEY.encode()) < 32:
    raise RuntimeError("MCP secret is too short")


def create_mcp_token(
    user: Principal,
    agent_id: str,
    *,
    lifetime_seconds: int = 300,
) -> str:

    tools = allowed_tools(
        user,
        agent_id,
    )

    if not tools:
        raise PermissionError("No MCP tools available")

    if not 1 <= lifetime_seconds <= 300:
        raise ValueError("Invalid token lifetime")
    now = datetime.now(timezone.utc)

    payload = {
        "sub": user.user_id,
        "tenant_id": user.tenant_id,
        "agent_id": agent_id,
        "iss": ISSUER_URL,
        "aud": RESOURCE_URL,
        "iat": now,
        "exp": now + timedelta(seconds=lifetime_seconds),
        "jti": str(uuid4()),
        "token_use": "mcp_access",
        "tools": sorted(tools),
    }

    return jwt.encode(
        payload,
        SECRET_KEY,
        algorithm=ALGORITHM,
    )


def verify_mcp_token(
    token: str,
) -> dict:

    payload = jwt.decode(
        token,
        SECRET_KEY,
        algorithms=[ALGORITHM],
        audience=RESOURCE_URL,
        issuer=ISSUER_URL,
        options={
            "require": [
                "sub",
                "tenant_id",
                "agent_id",
                "iss",
                "aud",
                "iat",
                "exp",
                "jti",
                "token_use",
                "tools",
            ],
        },
    )

    if payload["token_use"] != "mcp_access":
        raise jwt.InvalidTokenError("Invalid token purpose")

    if not isinstance(payload["tools"], list):
        raise jwt.InvalidTokenError("Invalid tool scopes")

    return payload
