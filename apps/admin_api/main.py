from apps.admin_api.routers.quotes import router as quote_router
import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from packages.queue.recovery import run_relay
from packages.sandbox.sweeper import run_sweeper
from packages.governance.workflows import run_worker
from packages.governance.automation import run_automation
from packages.registry.catalog_sync import run_sync
from apps.admin_api.routers.platform_governance import router as platform_router

from fastapi import (
    FastAPI,
    Depends,
    HTTPException,
    Request,
)
from fastapi.responses import JSONResponse

from pydantic import BaseModel, Field, SecretStr

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, TimeoutError as DatabasePoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.session import (
    engine,
    get_db,
)

from packages.security.auth import (
    create_access_token,
    get_current_user,
)

from packages.services.user_service import (
    Principal,
    UserService,
)

from packages.repositories.user_repository import UserRepository

from packages.middlewares.request_context import register_request_middleware
from apps.admin_api.routers.runtime_auth import (
    router as runtime_auth_router,
)

from apps.admin_api.routers.agents import (
    router as agents_router,
)

from apps.admin_api.routers.mcp_auth import (
    router as mcp_auth_router,
)

from apps.admin_api.routers.operations import (
    router as operations_router,
)

from apps.admin_api.routers.studio import (
    router as studio_router,
    viewer as studio_viewer,
)

from apps.admin_api.routers.day06_evidence import build_router as build_evidence_router
from apps.admin_api.routers.data_sources import router as data_sources_router
from apps.admin_api.routers.quote_analysis import router as quote_analysis_router
from packages.data_sources.query_service import reader_engine
from apps.admin_api.routers.knowledge import router as knowledge_router
from apps.admin_api.routers.libraries import router as libraries_router
from packages.knowledge.library_jobs import run_jobs
from apps.admin_api.routers.files import (
    router as files_router,
)
from apps.admin_api.routers.coding_apps import api_router as coding_apps_router

from apps.admin_api.routers.catalog_management import router as catalog_management_router
from apps.admin_api.routers.cost_observability import router as cost_observability_router
from apps.admin_api.routers.sandboxes import router as sandboxes_router
from apps.admin_api.routers.quotas import router as quotas_router

from apps.admin_api.routers.iam import (
    router as iam_router,
)


@asynccontextmanager
async def lifespan(app: FastAPI):

    relay = asyncio.create_task(run_relay(), name="sandbox-audit-relay")
    sweeper = asyncio.create_task(run_sweeper(), name="sandbox-sweeper")
    indexer = asyncio.create_task(run_jobs(), name="knowledge-indexer")
    worker = asyncio.create_task(run_worker(), name="governed-workflows")
    automation = asyncio.create_task(run_automation(), name="governance-automation")
    catalog_sync = asyncio.create_task(run_sync(), name="nacos-catalog-sync")
    from packages.tooling.quota_policy import load_quota_rows
    try:
        await load_quota_rows(force=True)
    except Exception:
        pass
    try:
        yield
    finally:
        catalog_sync.cancel()
        with suppress(asyncio.CancelledError):
            await catalog_sync
        worker.cancel()
        automation.cancel()
        with suppress(asyncio.CancelledError):
            await automation
        with suppress(asyncio.CancelledError):
            await worker
        relay.cancel()
        sweeper.cancel()
        indexer.cancel()
        with suppress(asyncio.CancelledError):
            await indexer
        with suppress(asyncio.CancelledError):
            await relay
        with suppress(asyncio.CancelledError):
            await sweeper
        await reader_engine.dispose()
        await engine.dispose()


app = FastAPI(title="Enterprise Agent OS", version="0.2.0", lifespan=lifespan)


@app.exception_handler(OperationalError)
@app.exception_handler(DatabasePoolTimeout)
async def database_unavailable(request: Request, exc: Exception):
    # 只记录错误类型，避免数据库连接信息进入响应或日志。
    logging.getLogger("uvicorn.error").warning(
        "database_unavailable request_id=%s error_type=%s",
        getattr(request.state, "request_id", "unknown"), type(exc).__name__,
    )
    return JSONResponse(
        status_code=503,
        content={"detail": "数据库暂不可用，请稍后重试或联系管理员。", "code": "DB_UNAVAILABLE"},
    )

app.include_router(platform_router)
app.include_router(agents_router)
app.include_router(quote_router)
app.include_router(runtime_auth_router)
app.include_router(mcp_auth_router)
app.include_router(operations_router)
app.include_router(studio_router)
app.include_router(build_evidence_router(studio_viewer))
app.include_router(quote_analysis_router)
app.include_router(files_router)
app.include_router(coding_apps_router)
app.include_router(data_sources_router)
app.include_router(knowledge_router)
app.include_router(libraries_router)
app.include_router(iam_router)
app.include_router(catalog_management_router)
app.include_router(cost_observability_router)
app.include_router(sandboxes_router)
app.include_router(quotas_router)
register_request_middleware(app)


class LoginRequest(BaseModel):

    username: str = Field(min_length=1, max_length=100)

    password: SecretStr


@app.get("/health")
async def health():

    return {"status": "ok"}


@app.get("/ready")
async def ready(db: AsyncSession = Depends(get_db)):

    try:

        await db.execute(text("SELECT 1"))

    except Exception:

        raise HTTPException(status_code=503, detail="Database unavailable")

    return {"status": "ready", "database": "connected"}


@app.post("/api/v1/auth/login")
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):

    service = UserService(db)

    user = await service.authenticate(body.username, body.password.get_secret_value())

    return {"access_token": create_access_token(user), "token_type": "bearer"}


@app.get("/api/v1/auth/me")
async def me(
    request: Request,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    profile = await UserService(db).build_profile(user)

    return {"request_id": request.state.request_id, "user": profile}


@app.get("/api/v1/reviews")
async def list_reviews(
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    if "review:read" not in user.permissions:

        raise HTTPException(status_code=403, detail="无权查看审批任务")

    tasks = await UserRepository(db).list_reviews(user.tenant_id)

    return {
        "total": len(tasks),
        "items": [
            {
                "review_id": task.id,
                "title": task.title,
            }
            for task in tasks
        ],
    }


@app.get("/api/v1/reviews/{review_id}")
async def get_review(
    review_id: str,
    user: Principal = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):

    repository = UserRepository(db)

    task = await repository.get_review(review_id, user.tenant_id)

    if not task:

        raise HTTPException(status_code=404, detail="审批任务不存在")

    if "review:read" not in user.permissions:

        raise HTTPException(status_code=403, detail="无权查看审批任务")

    return {
        "review_id": task.id,
        "title": task.title,
        "tenant_id": task.tenant_id,
        "reviewer": user.username,
        "can_approve": ("review:approve" in user.permissions),
    }
