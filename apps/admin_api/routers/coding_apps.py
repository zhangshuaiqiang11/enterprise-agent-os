"""Owner-scoped build/run controls and an isolated-origin application preview proxy."""

from datetime import datetime, timedelta, timezone
import os
from urllib.parse import urlsplit

import jwt
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse

from opensandbox import Sandbox

from packages.database.session import get_db
from packages.security.auth import ALGORITHM, AUDIENCE, ISSUER, SECRET_KEY, get_current_user
from packages.services.coding_apps import (
    authorize_preview,
    launch_coding_app,
    owned_run,
    serialize_run,
    stop_coding_app,
)
from packages.services.user_service import Principal, UserService
from packages.sandbox.opensandbox_runtime import connection_config, sandbox_endpoint_url


api_router = APIRouter(prefix="/api/v1/coding-apps", tags=["Coding Agent 隔离运行"])
preview_router = APIRouter(prefix="/api/v1/coding-apps", tags=["私有应用预览"])
PREVIEW_COOKIE_LIFETIME = 90
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class LaunchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(min_length=18, max_length=64, pattern=r"^f-[a-f0-9]+$")
    version: int = Field(ge=1)


def _portal_origins() -> set[str]:
    raw = os.getenv("CODING_APP_ALLOWED_ORIGINS", "")
    configured = {
        value.strip().rstrip("/")
        for value in raw.split(",")
        if value.strip()
    }
    if configured:
        return configured
    return {
        "http://127.0.0.1:15173",
        "http://127.0.0.1:15174",
        "http://localhost:15173",
        "http://localhost:15174",
    }


def _preview_origin(portal_origin: str) -> str:
    parts = urlsplit(portal_origin)
    try:
        port = int(os.getenv("CODING_PREVIEW_PORT", "18003"))
    except ValueError as exc:
        raise HTTPException(503, "预览服务端口配置无效。") from exc
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}:{port}"


@api_router.post("", status_code=201)
async def launch(
    body: LaunchBody,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    record = await launch_coding_app(db, user, body.file_id, body.version)
    return {
        **serialize_run(record),
        "preview_page": f"/studio/apps/{record.id}",
    }


@api_router.get("/{run_id}")
async def status(
    run_id: str,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not run_id.isalnum() or len(run_id) != 32:
        raise HTTPException(404, "项目运行记录不存在或当前无权访问。")
    return serialize_run(await owned_run(db, user, run_id))


@api_router.post("/{run_id}/stop")
async def stop(
    run_id: str,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not run_id.isalnum() or len(run_id) != 32:
        raise HTTPException(404, "项目运行记录不存在或当前无权访问。")
    return serialize_run(await stop_coding_app(db, user, run_id))


@api_router.post("/{run_id}/restart", status_code=201)
async def restart(
    run_id: str,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not run_id.isalnum() or len(run_id) != 32:
        raise HTTPException(404, "项目运行记录不存在或当前无权访问。")
    prior = await owned_run(db, user, run_id)
    record = await launch_coding_app(db, user, prior.source_file_id, prior.source_version)
    return {**serialize_run(record), "preview_page": f"/studio/apps/{record.id}"}


@api_router.post("/{run_id}/preview-session")
async def create_preview_session(
    run_id: str,
    request: Request,
    response: Response,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not run_id.isalnum() or len(run_id) != 32:
        raise HTTPException(404, "项目运行记录不存在或当前无权访问。")
    record = await owned_run(db, user, run_id)
    await authorize_preview(db, user, record)
    portal_origin = request.headers.get("origin", "").rstrip("/")
    if portal_origin not in _portal_origins():
        raise HTTPException(403, "当前工作台来源未获准打开私有预览。")
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": user.user_id,
            "tenant_id": user.tenant_id,
            "run_id": run_id,
            "purpose": "coding_app_preview",
            "iss": ISSUER,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + timedelta(seconds=PREVIEW_COOKIE_LIFETIME),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    preview_origin = _preview_origin(portal_origin)
    preview_path = f"/api/v1/coding-apps/{run_id}/preview/"
    response.set_cookie(
        key=f"coding_app_preview_{run_id}",
        value=token,
        max_age=PREVIEW_COOKIE_LIFETIME,
        expires=PREVIEW_COOKIE_LIFETIME,
        # The same cookie authorizes the document and its static assets as well
        # as the API. Limiting it to the API subpath made the iframe's HTML and
        # JS requests arrive without the owner-bound capability.
        path=preview_path.removesuffix("api"),
        secure=urlsplit(preview_origin).scheme == "https",
        httponly=True,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "preview_url": preview_origin + preview_path,
        "expires_in_seconds": PREVIEW_COOKIE_LIFETIME,
        "renew_after_seconds": 45,
    }


async def _preview_identity(
    request: Request, run_id: str, db: AsyncSession
) -> tuple[Principal, object]:
    cookie_name = f"coding_app_preview_{run_id}"
    token = request.cookies.get(cookie_name)
    if not token:
        raise HTTPException(404, "应用预览不存在或授权已失效。")
    try:
        claims = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["sub", "tenant_id", "run_id", "purpose", "iat", "exp"]},
        )
    except jwt.InvalidTokenError as exc:
        raise HTTPException(404, "应用预览不存在或授权已失效。") from exc
    if claims.get("purpose") != "coding_app_preview" or claims.get("run_id") != run_id:
        raise HTTPException(404, "应用预览不存在或授权已失效。")
    try:
        user = await UserService(db).get_principal(str(claims["sub"]))
    except HTTPException as exc:
        raise HTTPException(404, "应用预览不存在或授权已失效。") from exc
    if user.tenant_id != claims.get("tenant_id"):
        raise HTTPException(404, "应用预览不存在或授权已失效。")
    record = await owned_run(db, user, run_id)
    await authorize_preview(db, user, record)
    return user, record


async def _proxy_app(request: Request, run_id: str, path: str, db: AsyncSession):
    _user, record = await _preview_identity(request, run_id, db)
    if "\\" in path or "\x00" in path or any(part == ".." for part in path.split("/")):
        raise HTTPException(404, "预览路径无效。")
    if not record.sandbox_id:
        raise HTTPException(410, "该预览已停止或已过期。")
    try:
        sandbox = await Sandbox.connect(record.sandbox_id, connection_config=connection_config())
        port = 8000 if path == "api" or path.startswith("api/") else 4173
        endpoint = await sandbox.get_endpoint(port)
        await sandbox.close()
    except Exception as exc:
        raise HTTPException(410, "该预览实例已停止或已过期。") from exc

    body = await request.body()
    if len(body) > MAX_REQUEST_BYTES:
        raise HTTPException(413, "预览请求超过大小限制。")
    upstream_path = path or ""
    target = sandbox_endpoint_url(endpoint) + ("/" + upstream_path if upstream_path else "/")
    if request.url.query:
        target += "?" + request.url.query
    forwarded_headers = {}
    for header in ("accept", "content-type", "range", "if-none-match", "if-modified-since"):
        value = request.headers.get(header)
        if value:
            forwarded_headers[header] = value
    forwarded_headers.update(endpoint.headers)
    try:
        async with httpx.AsyncClient(
            trust_env=False,
            timeout=httpx.Timeout(connect=4, read=25, write=10, pool=4),
            follow_redirects=False,
        ) as client:
            async with client.stream(
                request.method,
                target,
                headers=forwarded_headers,
                content=body,
            ) as upstream:
                chunks = bytearray()
                async for chunk in upstream.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_RESPONSE_BYTES:
                        raise HTTPException(502, "预览响应超过平台限制。")
                headers = {}
                for name in ("content-type", "cache-control", "etag", "last-modified"):
                    value = upstream.headers.get(name)
                    if value:
                        headers[name] = value
                headers["Cache-Control"] = "private, no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Content-Security-Policy"] = (
                    "default-src 'self' data: blob:; "
                    "script-src 'self' 'unsafe-inline' blob:; "
                    "style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data: blob:; connect-src 'self'; "
                    "object-src 'none'; base-uri 'self'; "
                    f"frame-ancestors {_portal_origins_csp()}"
                )
                return Response(
                    content=bytes(chunks),
                    status_code=upstream.status_code,
                    headers=headers,
                )
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(502, "隔离应用暂时无法响应。") from exc


def _portal_origins_csp() -> str:
    return " ".join(sorted(_portal_origins()))


@preview_router.api_route(
    "/{run_id}/preview",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
async def preview_root_redirect(run_id: str):
    if not run_id.isalnum() or len(run_id) != 32:
        raise HTTPException(404, "应用预览不存在或授权已失效。")
    return RedirectResponse(
        f"/api/v1/coding-apps/{run_id}/preview/",
        status_code=307,
        headers={"Cache-Control": "no-store"},
    )


@preview_router.api_route(
    "/{run_id}/preview/{path:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def preview_application(
    run_id: str,
    request: Request,
    path: str = "",
    db: AsyncSession = Depends(get_db),
):
    if not run_id.isalnum() or len(run_id) != 32:
        raise HTTPException(404, "应用预览不存在或授权已失效。")
    return await _proxy_app(request, run_id, path, db)
