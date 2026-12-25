import asyncio

from fastapi import (
    Depends,
    HTTPException,
    Request,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from packages.database.models import StudioRun
from packages.database.session import SessionLocal

from packages.storage.asset_gate import Actor

from packages.sandbox.opensandbox_runtime import (
    CleanupFailed,
    CommandTimedOut,
)

from apps.admin_api.main import app
from apps.admin_api.routers import studio

from scripts.labs.day05_01 import EDITOR
from scripts.labs.day05_02 import execute


class SandboxInput(BaseModel):

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(pattern=r"^[a-z0-9-]{1,32}$")


@app.post("/api/v1/labs/day05/sandbox")
async def start_sandbox_lab(
    body: SandboxInput,
    request: Request,
    user=Depends(studio.viewer),
):

    run_id = await studio.create(
        user,
        request,
        "day05-sandbox",
        "live",
        topic="Day05 沙箱生命周期实验",
    )

    async def emit(kind, **fields):

        async with SessionLocal.begin() as db:

            run = await db.scalar(
                studio.scope(user).where(StudioRun.id == run_id).with_for_update()
            )

            if run is None:
                raise RuntimeError("RUN_NOT_FOUND")

            studio.event(
                run,
                "沙箱运行时",
                kind,
                "running",
                **fields,
            )

    async def finish(status, **fields):

        async with SessionLocal.begin() as db:

            run = await db.scalar(
                studio.scope(user).where(StudioRun.id == run_id).with_for_update()
            )

            if run is None:
                raise RuntimeError("RUN_NOT_FOUND")

            studio.event(
                run,
                "day05-sandbox",
                "run.end",
                status,
                **fields,
            )

    grants = ()

    if (
        user.tenant_id,
        user.user_id,
    ) == (
        EDITOR.tenant,
        EDITOR.user,
    ):
        grants = ("lab:asset:read",)

    actor = Actor(
        tenant=user.tenant_id,
        user=user.user_id,
        permissions=(
            *user.permissions,
            *grants,
        ),
    )

    try:

        shots = await execute(
            actor=actor,
            file_id=body.file_id,
            run_id=run_id,
            emit=emit,
        )

    except PermissionError:

        await finish(
            "denied",
            error_code="FILE_DENIED",
        )

        raise HTTPException(
            status_code=404,
            detail="素材不可用",
            headers={"X-Run-ID": run_id},
        )

    except CommandTimedOut:

        await finish(
            "failed",
            error_code="COMMAND_TIMEOUT",
        )

        raise HTTPException(
            status_code=504,
            detail="沙箱执行超时",
            headers={"X-Run-ID": run_id},
        )

    except CleanupFailed:

        await finish(
            "partial",
            error_code="CLEANUP_FAILED",
        )

        raise HTTPException(
            status_code=502,
            detail="沙箱清理失败",
            headers={"X-Run-ID": run_id},
        )

    except asyncio.CancelledError:

        await asyncio.shield(
            finish(
                "cancelled",
                error_code="REQUEST_CANCELLED",
            )
        )

        raise

    except Exception as exc:

        await finish(
            "failed",
            error_code="SANDBOX_ERROR",
            error_type=type(exc).__name__,
        )

        raise HTTPException(
            status_code=502,
            detail="沙箱执行失败",
            headers={"X-Run-ID": run_id},
        )

    await finish(
        "completed",
        shots=shots,
    )

    return {
        "run_id": run_id,
        "shots": shots,
    }
