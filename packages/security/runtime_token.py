import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from dotenv import load_dotenv

from packages.services.user_service import Principal

load_dotenv()


RUNTIME_SECRET_KEY = os.environ["RUNTIME_JWT_SECRET_KEY"]

RUNTIME_AUDIENCE = os.getenv(
    "RUNTIME_JWT_AUDIENCE",
    "agent-runtime-api",
)

JWT_ISSUER = os.environ["JWT_ISSUER"]

RUNTIME_TOKEN_MINUTES = int(os.getenv("RUNTIME_JWT_EXPIRE_MINUTES", "86400"))

ALGORITHM = "HS256"


if len(RUNTIME_SECRET_KEY.encode()) < 32:
    raise RuntimeError("Runtime JWT secret must contain at least 32 bytes")

if not 1 <= RUNTIME_TOKEN_MINUTES <= 86400:
    raise RuntimeError("Invalid runtime token lifetime")


def create_runtime_token(user: Principal) -> str:

    now = datetime.now(timezone.utc)

    payload = {
        "sub": user.user_id,
        "tenant_id": user.tenant_id,
        "iss": JWT_ISSUER,
        "aud": RUNTIME_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=RUNTIME_TOKEN_MINUTES),
        "jti": str(uuid4()),
        "token_use": "agent_runtime",
    }

    return jwt.encode(
        payload,
        RUNTIME_SECRET_KEY,
        algorithm=ALGORITHM,
    )


def verify_runtime_token(token: str) -> dict:

    payload = jwt.decode(
        token,
        RUNTIME_SECRET_KEY,
        algorithms=[ALGORITHM],
        issuer=JWT_ISSUER,
        audience=RUNTIME_AUDIENCE,
        options={
            "require": [
                "sub",
                "tenant_id",
                "iss",
                "aud",
                "iat",
                "exp",
                "jti",
                "token_use",
            ],
        },
    )

    if payload["token_use"] != "agent_runtime":
        raise jwt.InvalidTokenError("Invalid token type")

    if not isinstance(payload["tenant_id"], str):
        raise jwt.InvalidTokenError("Invalid tenant")

    return payload
