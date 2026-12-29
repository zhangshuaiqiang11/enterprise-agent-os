"""Studio workflow for a bounded, independently reviewed quotation report."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Annotated, Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.admin_api.routers import studio
from packages.database.approvals import ExecutionApproval
from packages.database.models import StudioRun, User
from packages.database.session import get_db
from packages.knowledge.service import evidence
from packages.queue.jobs import MAX_ATTEMPTS, RETRYABLE, cancel, current_attempt, db_time, enqueue, key_digest
from packages.quote_analysis.observation import observe_run, summarize
from packages.quote_analysis.workflow import MODE, canonical, quotes
from packages.services.file_service import FileService, FileServiceError
from packages.services.user_service import Principal, UserService
from packages.storage.object_store import get_object_store

router = APIRouter(prefix="/api/v1/studio/quote-analysis/runs", tags=["Studio 报价分析"])
Current = Annotated[Principal, Depends(studio.viewer)]
Session = Annotated[AsyncSession, Depends(get_db)]
Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: Id
    period: str = Field(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$")
    manifest_file_id: Id
    policy_file_id: Id
    knowledge_source_id: Id
    sql_source_id: Id
    reviewer: str = Field(min_length=1, max_length=100)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


async def _run(db, user, run_id):
    run = await db.scalar(select(StudioRun).where(
        StudioRun.id == run_id, StudioRun.tenant == user.tenant_id,
    ).with_for_update())
    if not run or run.doc.get("mode") != MODE or run.doc.get("deleted"):
        raise HTTPException(404, "报价分析不存在或不可访问")
    config = run.doc["analysis_config"]
    if user.user_id != run.owner and (
        user.user_id != config["reviewer_id"] or "review:approve" not in user.permissions
    ):
        raise HTTPException(404, "报价分析不存在或不可访问")
    return run, config


def _file_error(exc):
    return HTTPException(exc.status_code, {"code": exc.code, "message": exc.message})


@router.post("", status_code=202)
async def submit(body: Submission, user: Current, db: Session,
                 idempotency_key: Annotated[str, Header(min_length=1, max_length=128)]):
    if not {"quote:read", "file:read", "file:bind", "file:sandbox"} <= set(user.permissions):
        raise HTTPException(403, "报价分析需要报价和附件权限")
    digest = key_digest(user, "quote-analysis:" + idempotency_key)
    run_id = digest[:32]
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": digest})
    config = body.model_dump()
    prior = await db.get(StudioRun, run_id)
    if prior:
        if prior.owner != user.user_id or prior.tenant != user.tenant_id or prior.doc.get("deleted"):
            raise HTTPException(409, "已使用该请求键")
        if any(prior.doc["analysis_config"].get(k) != v for k, v in config.items()):
            raise HTTPException(409, "同一请求键对应不同输入")
        return {"run_id": run_id, "replayed": True}
    reviewer_id = await db.scalar(select(User.id).where(
        User.tenant_id == user.tenant_id, User.username == body.reviewer, User.is_active.is_(True),
    ))
    if not reviewer_id or reviewer_id == user.user_id:
        raise HTTPException(422, "请选择同租户内的独立审批人")
    reviewer = await UserService(db).get_principal(reviewer_id)
    if not {"agent:invoke", "review:approve"} <= set(reviewer.permissions):
        raise HTTPException(422, "所选人员缺少审批权限")
    config["reviewer_id"] = reviewer_id
    if body.manifest_file_id == body.policy_file_id:
        raise HTTPException(422, "报价清单和制度须分别登记")
    run = StudioRun(id=run_id, tenant=user.tenant_id, owner=user.user_id,
                    doc={"id": run_id, "name": "摄影摄像报价分析", "mode": MODE, "rev": 0,
                         "events": [], "state": {}, "analysis_config": config})
    studio.event(run, "入口", "analysis.accepted", "running", user.user_id)
    db.add(run)
    await db.flush()
    service = FileService(db, get_object_store())
    try:
        binding = await service.bind_to_task(user, run_id, body.manifest_file_id)
        if binding.project_id != body.project_id:
            raise HTTPException(422, "清单不属于所选项目")
        items = await service.list_bindings(user, run_id)
        if items[0]["size_bytes"] > 8192 or items[0]["media_kind"] != "text":
            raise HTTPException(422, "报价清单须为 8 KiB 以内的文本")
    except FileServiceError as exc:
        raise _file_error(exc) from None
    frozen = [{"file_id": i["file_id"], "version": i["pinned_version"], "sha256": i["sha256"]} for i in items]
    enqueue(db, run, frozen, await db_time(db), actor=user.user_id, request_key=digest)
    await db.commit()
    return {"run_id": run_id, "replayed": False}


async def _authorized_report(db, user, run, config, job):
    report = job.result
    if not report:
        raise HTTPException(409, "报告尚未生成")
    service = FileService(db, get_object_store())
    try:
        handle = await service.open_download(user, config["manifest_file_id"],
                                             version=job.bindings[0]["version"], require_published=True)
        if handle.version.sha256 != report["manifest_sha256"] or handle.file.status != "published":
            raise HTTPException(409, "清单发生变化")
    except FileServiceError as exc:
        raise _file_error(exc) from None
    policy = await evidence(db, user, report["policy"]["id"])
    if any(policy[k] != report["policy"][k] for k in ("file_id", "version", "sha256")):
        raise HTTPException(409, "制度版本已变更")
    try:
        await quotes(user, config["sql_source_id"], [row["id"] for row in report["rows"]])
    except FileServiceError as exc:
        raise _file_error(exc) from None
    return report


def _artifact(run, digest):
    return f"reports/quote-analysis/{run.id}/{digest}.json"


@router.get("/metrics")
async def metrics(
    user: Current, db: Session,
    hours: Annotated[int, Query(ge=1, le=168)] = 24,
):
    """Recent active runs submitted by this user, in this tenant."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    limit = 100
    docs = (await db.scalars(select(StudioRun.doc).where(
        StudioRun.tenant == user.tenant_id,
        StudioRun.owner == user.user_id,
        StudioRun.updated >= cutoff,
        StudioRun.doc["mode"].as_string() == MODE,
        func.coalesce(StudioRun.doc["deleted"].as_boolean(), False).is_(False),
    ).order_by(StudioRun.updated.desc(), StudioRun.id.desc()).limit(limit + 1))).all()
    sample = [observe_run(doc["events"]) for doc in docs[:limit]]
    return {"hours": hours, "limit": limit, "truncated": len(docs) > limit, **summarize(sample)}


@router.get("/{run_id}")
async def status(run_id: str, user: Current, db: Session):
    run, config = await _run(db, user, run_id)
    job = await current_attempt(db, run)
    approval = await db.get(ExecutionApproval, run_id)
    result = {"run_id": run_id, "status": approval.status if approval else ("waiting_approval" if job.status == "completed" else job.status),
              "job_status": job.status, "error_code": job.error, "attempt": job.number,
              "can_review": user.user_id != run.owner and user.user_id == config["reviewer_id"],
              "can_control": user.user_id == run.owner}
    if job.status == "completed":
        report = await _authorized_report(db, user, run, config, job)
        result.update(report=report, digest=hashlib.sha256(canonical(report)).hexdigest(),
                      policy_file_id=config["policy_file_id"])
        # Reviewer sees the independent decision screen and the same correlated events.
    result["observability"] = observe_run(run.doc["events"])
    result["events"] = [{k: event[k] for k in ("seq", "at", "kind", "status")} for event in run.doc["events"]]
    return result


@router.post("/{run_id}/decision")
async def decide(run_id: str, body: Decision, user: Current, db: Session):
    run, config = await _run(db, user, run_id)
    if (user.user_id == run.owner or user.user_id != config["reviewer_id"]
            or "review:approve" not in user.permissions):
        raise HTTPException(403, "须由指定的独立审批人处理")
    job = await current_attempt(db, run)
    if job.status != "completed":
        raise HTTPException(409, "任务尚未生成报告")
    report = await _authorized_report(db, user, run, config, job)
    digest = hashlib.sha256(canonical(report)).hexdigest()
    if digest != body.digest:
        raise HTTPException(409, "报告摘要不匹配，请刷新")
    previous = await db.get(ExecutionApproval, run_id)
    status_value = "completed" if body.decision == "approve" else "rejected"
    if previous:
        if previous.payload_digest == digest and previous.status == status_value:
            return {"status": status_value, "replayed": True}
        raise HTTPException(409, "本报告已完成审批")
    if body.decision == "approve":
        try:
            await asyncio.wait_for(asyncio.to_thread(
                get_object_store().put_bytes, _artifact(run, digest), canonical(report), "application/json",
            ), 8)
        except (BotoCoreError, ClientError, OSError, TimeoutError):
            raise HTTPException(503, "报告归档失败，可重试审批") from None
    db.add(ExecutionApproval(
        id=run_id, run_id=run_id, tenant_id=user.tenant_id, requester_id=run.owner,
        reviewer_id=user.user_id, action="quote_analysis_archive", target_resource=run_id,
        agent_chain=["customer-service", "pricing-agent"], required_permissions=["review:approve"],
        payload_json={"digest": digest, "artifact": body.decision == "approve"}, payload_digest=digest,
        risk_level="medium", summary="摄影摄像项目报价分析报告", status=status_value,
        decision_reason=body.decision, decided_at=datetime.now(timezone.utc),
    ))
    studio.event(run, "审批与归档", "analysis." + ("archived" if body.decision == "approve" else "rejected"),
                 status_value, user.user_id)
    await db.commit()
    return {"status": status_value, "replayed": False}


@router.get("/{run_id}/artifact")
async def download(run_id: str, user: Current, db: Session):
    run, config = await _run(db, user, run_id)
    record = await db.get(ExecutionApproval, run_id)
    if not record or record.status != "completed":
        raise HTTPException(404, "报告尚未归档")
    job = await current_attempt(db, run)
    await _authorized_report(db, user, run, config, job)
    try:
        data = await asyncio.wait_for(asyncio.to_thread(
            get_object_store().read_bytes, _artifact(run, record.payload_digest),
        ), 6)
    except (BotoCoreError, ClientError, OSError, TimeoutError):
        raise HTTPException(503, "报告读取失败") from None
    if hashlib.sha256(data).hexdigest() != record.payload_digest:
        raise HTTPException(503, "归档报告哈希不匹配")
    return Response(data, media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="quote-analysis.json"'})


@router.post("/{run_id}/control")
async def control(run_id: str, action: Literal["cancel", "retry"], attempt: int,
                  user: Current, db: Session):
    run, _ = await _run(db, user, run_id)
    job = await current_attempt(db, run)
    if run.owner != user.user_id or not job or job.number != attempt:
        raise HTTPException(409, "当前轮次不可操作，请刷新")
    if action == "cancel":
        cancel(run, job, user.user_id, await db_time(db))
    elif job.status in RETRYABLE and job.number < MAX_ATTEMPTS:
        enqueue(db, run, job.bindings, await db_time(db), actor=user.user_id,
                number=job.number + 1, retry_of=job.id)
    else:
        raise HTTPException(409, "当前轮次不可重试")
    await db.commit()
    return {"run_id": run_id}
