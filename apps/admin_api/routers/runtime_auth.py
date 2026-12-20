from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from packages.security.auth import get_current_user

from packages.security.runtime_token import (
    RUNTIME_TOKEN_MINUTES,
    create_runtime_token,
)

from packages.services.user_service import Principal

router = APIRouter(
    prefix="/api/v1/auth",
    tags=["Runtime Authentication"],
)


@router.post("/runtime-token")
async def issue_runtime_token(
    user: Principal = Depends(get_current_user),
):

    if "agent:invoke" not in user.permissions:
        raise HTTPException(
            status_code=403,
            detail="Agent invocation permission required",
        )

    token = create_runtime_token(user)

    return JSONResponse(
        content={
            "access_token": token,
            "token_type": "bearer",
            "expires_in": RUNTIME_TOKEN_MINUTES * 60,
        },
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
        },
    )
