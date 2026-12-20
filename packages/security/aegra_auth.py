import logging

import jwt

from fastapi import HTTPException as FastAPIHTTPException
from langgraph_sdk import Auth

from packages.database.session import SessionLocal

from packages.security.runtime_token import (
    verify_runtime_token,
)

from packages.services.user_service import UserService

logger = logging.getLogger(__name__)

auth = Auth()


def unauthorized():

    return Auth.exceptions.HTTPException(
        status_code=401,
        detail="Invalid or expired runtime token",
    )


@auth.authenticate
async def authenticate(headers: dict) -> dict:

    authorization = headers.get("authorization") or headers.get("Authorization") or ""

    scheme, _, token = authorization.partition(" ")

    if scheme.lower() != "bearer" or not token.strip():
        raise unauthorized()

    try:
        payload = verify_runtime_token(token.strip())

    except jwt.InvalidTokenError:
        raise unauthorized() from None

    try:
        async with SessionLocal() as db:

            principal = await UserService(db).get_principal(payload["sub"])

    except FastAPIHTTPException as exc:

        if exc.status_code in (401, 403, 404):
            raise unauthorized() from None

        raise

    if principal.tenant_id != payload["tenant_id"]:
        raise unauthorized()

    if ":" in principal.tenant_id or ":" in principal.user_id:
        raise unauthorized()

    identity = f"{principal.tenant_id}:" f"{principal.user_id}"

    logger.info(
        "Runtime authentication succeeded identity=%s",
        identity,
    )

    return {
        "identity": identity,
        "display_name": principal.username,
        "is_authenticated": True,
        "user_id": principal.user_id,
        "tenant_id": principal.tenant_id,
        "roles": list(principal.roles),
        "permissions": list(principal.permissions),
    }


@auth.on
async def authorize_resource(ctx, value):

    permissions = set(ctx.permissions or [])

    resource = ctx.resource
    action = ctx.action

    logger.info(
        "Runtime authorization identity=%s resource=%s action=%s",
        ctx.user.identity,
        resource,
        action,
    )

    if "agent:invoke" not in permissions:
        return False

    if resource == "assistants":
        return action in {"read", "search"}

    if resource != "threads":
        return False

    if action in {"create", "read", "search"}:
        return True

    if action == "create_run":

        required_permissions = {
            "review:read",
            "review:approve",
        }

        return required_permissions.issubset(permissions)

    return False
