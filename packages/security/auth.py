import os
import jwt

from datetime import (
    datetime,
    timedelta,
    timezone,
)

from uuid import uuid4

from dotenv import load_dotenv

from fastapi import (
    Depends,
    HTTPException,
    Request,
)

from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)

from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.session import get_db

from packages.services.user_service import (
    Principal,
    UserService,
)

load_dotenv()


SECRET_KEY = os.environ["JWT_SECRET_KEY"]

ALGORITHM = "HS256"

ISSUER = os.environ["JWT_ISSUER"]

AUDIENCE = os.environ["JWT_AUDIENCE"]

TOKEN_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_MINUTES", "86400"))

if len(SECRET_KEY.encode()) < 32:
    raise RuntimeError("JWT密钥长度不足")


bearer = HTTPBearer(auto_error=False)


def create_access_token(user: Principal) -> str:

    now = datetime.now(timezone.utc)

    return jwt.encode(
        {
            "sub": user.user_id,
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + timedelta(minutes=TOKEN_MINUTES),
            "jti": str(uuid4()),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> Principal:

    unauthorized = HTTPException(
        status_code=401,
        detail="无效或过期的访问凭证",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise unauthorized

    try:

        payload = jwt.decode(
            credentials.credentials,
            SECRET_KEY,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["sub", "exp", "iat", "iss", "aud", "jti"]},
        )

    except jwt.InvalidTokenError:

        raise unauthorized

    service = UserService(db)

    principal = await service.get_principal(payload["sub"])

    request.state.principal = principal

    return principal
