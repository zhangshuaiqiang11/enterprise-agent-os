from uuid import uuid4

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

from apps.admin_api.main import app

from apps.admin_api.routers import studio

from packages.database.models import StudioRun

from packages.database.session import SessionLocal

from packages.storage.asset_gate import (
    Actor,
    read_for_task,
)

from scripts.labs.day05_01 import (
    BOARD,
    CATALOG,
    EDITOR,
    SAMPLE,
    TASK,
)


class FileInput(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
    )

    file_id: str = Field(
        pattern=r"^[a-z0-9-]{1,32}$",
    )


@app.post("/api/v1/labs/day05/inspect")
async def inspect_file(
    body: FileInput,
    request: Request,
    user=Depends(studio.viewer),
):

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
        user.tenant_id,
        user.user_id,
        (*user.permissions, *grants),
    )

    calls = []

    def load(key):

        calls.append(key)

        return {
            BOARD.key: SAMPLE,
        }[key]

    run = StudioRun(
        id=uuid4().hex,
        tenant=user.tenant_id,
        owner=user.user_id,
        doc={
            "name": "lab-editor",
            "mode": "live",
            "rev": 0,
            "state": {},
            "events": [],
            "request": request.state.request_id,
        },
    )

    run.doc["id"] = run.id

    studio.event(
        run,
        "入口",
        "start",
        "running",
        user.user_id,
        topic="Day05 分镜权限实验",
        pos=0,
    )

    code = 200

    try:

        decision, data = read_for_task(
            actor,
            TASK,
            body.file_id,
            CATALOG,
            load,
        )

        studio.event(
            run,
            "文件授权",
            "file.check",
            "running",
            access_reason=decision.reason,
            reads=len(calls),
        )

        if decision.allowed:

            studio.event(
                run,
                "读取样本",
                "file.read",
                "running",
                size=len(data),
            )

            status = "completed"

        else:

            status = "denied"
            code = 404

    except Exception:

        status = "failed"
        code = 500

    studio.event(
        run,
        "lab-editor",
        "agent.return",
        status,
        reads=len(calls),
    )

    run_id = run.id

    async with SessionLocal.begin() as db:

        db.add(run)

    if code != 200:

        message = "素材不可用" if code == 404 else "样本处理失败"

        raise HTTPException(
            code,
            detail=message,
            headers={
                "X-Run-ID": run_id,
            },
        )

    return {
        "run_id": run_id,
        "reads": len(calls),
    }
