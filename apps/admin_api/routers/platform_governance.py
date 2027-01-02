"""Governed connector discovery, durable workflows, model arena and release evidence."""
import asyncio
import hashlib
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from packages.governance.model_limits import DEEPSEEK_MAX_OUTPUT_TOKENS
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services.user_service import Principal
from packages.services.catalog_management import admin
from packages.services.iam_service import IamService
from packages.governance import connectors, workflows, model_gateway
from packages.governance.platform_models import CapabilityRegistration, PlatformEvidence, WorkflowRun

router = APIRouter(prefix="/api/v1/platform", tags=["平台治理"])


@router.post("/nacos/sync")
async def sync_nacos(user: Principal = Depends(get_current_user)):
    admin(user)
    import httpx
    from packages.registry.catalog_sync import sync_tenant
    try:
        return await sync_tenant(user.tenant_id)
    except (RuntimeError, httpx.HTTPError, ValueError) as exc:
        message = str(exc) if isinstance(exc, RuntimeError) else "Nacos 请求失败，请检查连接和权限"
        raise HTTPException(502, message) from None


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(Body):
    provider: str = Field(pattern=connectors.NAME)
    name: str = Field(min_length=1, max_length=160)
    users: list[str] = Field(default_factory=list, max_length=50)
    roles: list[str] = Field(default_factory=list, max_length=30)


class Semantic(Body):
    text: str = Field(min_length=1, max_length=4000)
    capability_ids: list[str] = Field(min_length=1, max_length=8)
    model: str | None = Field(default=None, max_length=100)


class AutoPlan(Body):
    text: str = Field(min_length=1, max_length=4000)
    model: str | None = Field(default=None, max_length=100)


@router.post("/plan/discover")
async def discover_plan(body: AutoPlan, user: Principal = Depends(get_current_user)):
    if "agent:invoke" not in user.permissions:
        raise HTTPException(403, "缺少调用权限")
    return (await workflows.discover_plan(user, body.text, body.model)).model_dump()


class Arena(Body):
    text: str = Field(min_length=1, max_length=4000)
    images: list[str] = Field(default_factory=list, max_length=3)
    models: list[str] = Field(min_length=2, max_length=4)
    expected: list[str] = Field(default_factory=list, max_length=10)
    max_tokens: int = Field(default=DEEPSEEK_MAX_OUTPUT_TOKENS, ge=64, le=DEEPSEEK_MAX_OUTPUT_TOKENS)
    capture_fixture: bool = False


class Versions(Body):
    agent_id: str = Field(pattern=r"^asset-[a-f0-9]{32}$")
    versions: list[int] = Field(min_length=2, max_length=4)
    text: str = Field(min_length=1, max_length=2000)
    expected: list[str] = Field(default_factory=list, max_length=10)
    capture_fixture: bool = False


class Gate(Body):
    agent_id: str = Field(pattern=r"^asset-[a-f0-9]{32}$")
    version: int = Field(ge=1)
    evidence_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def registration(row):
    return {"id": row.id, "provider": row.provider, "name": row.capability, "kind": row.kind,
            "enabled": row.enabled, "digest": row.digest, **row.definition}


@router.get("/providers")
async def list_providers(user: Principal = Depends(get_current_user)):
    admin(user)
    return {"items": [{"id": k, "kind": p.kind, "allowed": p.read_only}
        for k, p in connectors.providers().items() if user.tenant_id in p.tenants]}


@router.get("/providers/{provider}/discover")
async def discover(provider: str, user: Principal = Depends(get_current_user)):
    admin(user)
    return {"items": await connectors.discover(connectors.provider_for(provider, user.tenant_id), user)}


@router.get("/registrations")
async def registrations(usable: bool = False, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(CapabilityRegistration).where(
        CapabilityRegistration.tenant_id == user.tenant_id).order_by(CapabilityRegistration.created_at.desc()))).all()
    from fastapi import HTTPException
    def visible(r):
        if usable:
            return connectors.allowed(r, user)
        try:
            admin(user)
            return True
        except HTTPException:
            return connectors.allowed(r, user)
    return {"items": [registration(r) for r in rows if visible(r)]}


@router.post("/registrations", status_code=201)
async def register(body: Registration, request: Request, user: Principal = Depends(get_current_user),
                   db: AsyncSession = Depends(get_db)):
    from packages.database.models import User, Role
    people = set((await db.scalars(select(User.id).where(User.tenant_id == user.tenant_id, User.is_active))).all())
    roles = set((await db.scalars(select(Role.code))).all())
    if set(body.users) - people or set(body.roles) - roles:
        raise HTTPException(422, "授权对象不存在")
    # Check administration before reading any provider.
    admin(user)
    row = await connectors.register(db, user, body.provider, body.name, body.users, body.roles, request.state.request_id)
    return registration(row)


@router.post("/registrations/{rid}/disable")
async def disable(rid: str, request: Request, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    admin(user)
    row = await db.scalar(select(CapabilityRegistration).where(CapabilityRegistration.id == rid,
        CapabilityRegistration.tenant_id == user.tenant_id).with_for_update())
    if not row:
        raise HTTPException(404, "能力不存在")
    row.enabled = False
    row.definition = dict(row.definition, revision=row.definition.get("revision", 1)+1)
    IamService(db)._audit(user, "connector.disable", "capability", rid, {}, request.state.request_id)
    await db.commit()
    return registration(row)


@router.post("/plan")
async def plan(body: Semantic, user: Principal = Depends(get_current_user)):
    return (await workflows.semantic_plan(user, body.text, body.capability_ids, body.model)).model_dump()


@router.post("/runs", status_code=201)
async def enqueue(body: workflows.Plan, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = await workflows.enqueue(db, user, body)
    return {"id": row.id, "status": row.status}


class Template(Body):
    name: str = Field(min_length=1, max_length=100)
    plan: workflows.Plan


@router.post("/templates", status_code=201)
async def save_template(body: Template, request: Request, user: Principal = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    admin(user)
    pins = await workflows.pin(db, user, body.plan)
    row = PlatformEvidence(id=uuid4().hex, tenant_id=user.tenant_id, kind="workflow_template",
        fingerprint=hashlib.sha256(connectors.encoded(body.plan.model_dump())).hexdigest(),
        data={"name":body.name, "plan":body.plan.model_dump(), "pins":pins, "enabled":True,
              "author":user.user_id})
    db.add(row)
    IamService(db)._audit(user, "workflow.template.create", "workflow_template", row.id, {}, request.state.request_id)
    await db.commit()
    return {"id":row.id, "name":body.name}


@router.get("/templates")
async def templates(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if "agent:invoke" not in user.permissions:
        raise HTTPException(403, "缺少调用权限")
    rows = (await db.scalars(select(PlatformEvidence).where(
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "workflow_template")
        .order_by(PlatformEvidence.created_at.desc()).limit(100))).all()
    visible = []
    for row in rows:
        if not row.data.get("enabled"):
            continue
        try:
            plan = workflows.Plan.model_validate(row.data["plan"])
            pins = await workflows.pin(db, user, plan)
            if pins != row.data["pins"]:
                continue
        except (HTTPException, ValueError):
            continue
        visible.append({"id":row.id, "name":row.data["name"], "plan":plan.model_dump()})
    return {"items":visible}


@router.post("/templates/{rid}/disable")
async def disable_template(rid: str, request: Request, user: Principal = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)):
    admin(user)
    row = await db.scalar(select(PlatformEvidence).where(PlatformEvidence.id == rid,
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "workflow_template").with_for_update())
    if not row:
        raise HTTPException(404, "模板不存在")
    row.data = {**row.data, "enabled":False}
    IamService(db)._audit(user, "workflow.template.disable", "workflow_template", rid, {}, request.state.request_id)
    await db.commit()
    return {"id":rid, "enabled":False}


@router.get("/runs")
async def runs(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(WorkflowRun).where(WorkflowRun.tenant_id == user.tenant_id,
        WorkflowRun.actor == user.user_id).order_by(WorkflowRun.created_at.desc()).limit(30))).all()
    return {"items": [{"id": r.id, "status": r.status, "created_at": r.created_at} for r in rows]}


@router.get("/runs/{rid}")
async def run_detail(rid: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = await workflows.owned(db, user, rid)
    return {"id": row.id, "status": row.status, "plan": row.plan, "checkpoints": row.checkpoints}


@router.post("/runs/{rid}/{action}")
async def run_action(rid: str, action: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if action == "rerun":
        row = await workflows.rerun(db, user, rid)
        return {"id": row.id, "status": row.status}
    row = await workflows.owned(db, user, rid, lock=True, reauthorize=action == "resume")
    if action == "resume" and row.status in {"failed", "paused"}:
        row.status = "queued"
        row.lease_token, row.lease_until = None, None
    elif action == "pause" and row.status in {"queued", "running"}:
        row.status, row.lease_token, row.lease_until = "paused", None, None
    elif action == "cancel" and row.status in {"queued", "running", "paused"}:
        row.status, row.lease_token, row.lease_until = "cancelled", None, None
    else:
        raise HTTPException(409, "当前状态不支持此操作")
    await db.commit()
    return {"id": row.id, "status": row.status}


@router.get("/models")
async def models(user: Principal = Depends(get_current_user)):
    return {"items": [{"id": k, "modalities": p.modalities, "rpm": p.rpm,
                       "daily_micro_usd": p.daily_micro_usd}
            for k,p in model_gateway.policies().items() if user.tenant_id in p.tenants]}


def evidence(db, user, kind, data):
    from packages.governance.connectors import encoded
    row = PlatformEvidence(id=uuid4().hex, tenant_id=user.tenant_id, kind=kind,
        fingerprint=hashlib.sha256(encoded(data)).hexdigest(), data=data | {"actor": user.user_id})
    db.add(row)
    return row


def checks(answer, expected):
    if any(not s.strip() or len(s) > 200 for s in expected):
        raise HTTPException(422, "断言需为 1–200 字")
    return {"total": len(expected), "matched": sum(s in answer for s in expected)}


@router.post("/arena/models")
async def model_arena(body: Arena, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    admin(user)
    if body.capture_fixture and not body.images:
        from packages.governance.fixture_safety import check_fixture
        check_fixture({"text":body.text, "expected":body.expected})
    import time
    if len(set(body.models)) != len(body.models):
        raise HTTPException(422, "模型不能重复")
    checks("", body.expected)
    async def one(alias):
        start = time.perf_counter()
        try:
            output = await model_gateway.generate(user, body.text, body.images, alias, body.max_tokens)
            return {"model": alias, "status": "completed", **output, "checks": checks(output["answer"], body.expected),
                    "elapsed_ms": round((time.perf_counter()-start)*1000, 1)}
        except HTTPException as exc:
            return {"model": alias, "status": "failed", "error": str(exc.detail),
                    "elapsed_ms": round((time.perf_counter()-start)*1000, 1)}
    rows = await asyncio.gather(*(one(m) for m in body.models))
    # Store only metrics, never prompts, images or model answers.
    metrics = [{k:v for k,v in row.items() if k not in {"answer", "error"}} for row in rows]
    from packages.governance.quality import case_key
    import json
    record = evidence(db, user, "model_arena", {"rows": metrics, "assertions": len(body.expected),
        "case_key":case_key(json.dumps([body.text, body.images, body.expected], ensure_ascii=False))})
    await db.flush()
    await collect_failures(db, user, record.id, rows, "model", 
        {"text": body.text, "expected": body.expected, "max_tokens": body.max_tokens}
        if body.capture_fixture and not body.images else None)
    await db.commit()
    return {"evidence_id": record.id, "rows": rows}


@router.post("/arena/versions")
async def version_arena(body: Versions, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from packages.governance import assets
    from packages.governance.asset_runtime import run_nodes, check_refs, fresh, prepare_nodes
    from packages.orchestration.governed import plan, summarize
    from packages.governance.asset_contract import TOOLS
    import time
    admin(user)
    if body.capture_fixture:
        from packages.governance.fixture_safety import check_fixture
        check_fixture({"text":body.text, "expected":body.expected})
    checks("", body.expected)
    if len(set(body.versions)) != len(body.versions):
        raise HTTPException(422, "版本不能重复")
    await assets.load(db, user, body.agent_id)
    configs = []
    for version in body.versions:
        release = await assets.release_at(db, body.agent_id, version)
        definition = assets.config(release)
        if await assets.validate(db, user, definition) != release.definition:
            raise HTTPException(409, "能力配置已变更")
        # Business evidence and public/model egress must never be mixed across versions.
        if definition.model or any(t.startswith("public_") for t in definition.tools):
            raise HTTPException(422, "版本对照仅支持本地业务能力；独立模型请使用模型对照")
        nodes = await prepare_nodes(user, body.text, definition)
        configs.append((version, definition, nodes, release.definition.get("skill_sha256"),
                        release.definition.get("custom_skill_hashes")))
    await db.commit()
    rows, refs_all = [], []
    for version, definition, nodes, digest, custom_hashes in configs:
        start = time.perf_counter()
        result, refs, answer = await run_nodes(user, body.text, nodes, definition, digest, custom_hashes=custom_hashes)
        refs_all.extend(refs)
        rows.append({"version": version, "status": result["status"], "answer": answer,
                     "checks": checks(answer, body.expected), "elapsed_ms": round((time.perf_counter()-start)*1000, 1)})
    current = await fresh(user)
    await check_refs(db, current, refs_all)
    metrics = [{k:v for k,v in row.items() if k != "answer"} for row in rows]
    from packages.governance.quality import case_key
    record = evidence(db, current, "version_arena", {"agent_id": body.agent_id, "case_key": case_key(body.text), "rows": metrics,
                                                   "assertions": len(body.expected)})
    await db.flush()
    await collect_failures(db, current, record.id, rows, "version",
        {"text": body.text, "expected": body.expected, "agent_id": body.agent_id} if body.capture_fixture else None)
    await db.commit()
    return {"evidence_id": record.id, "rows": rows}


@router.post("/gates")
async def gate(body: Gate, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from packages.governance import assets
    admin(user)
    await assets.load(db, user, body.agent_id)
    await assets.release_at(db, body.agent_id, body.version)
    record = await db.scalar(select(PlatformEvidence).where(PlatformEvidence.id == body.evidence_id,
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "version_arena"))
    if not record or record.data["agent_id"] != body.agent_id:
        raise HTTPException(404, "版本评估证据不存在")
    if not any(r.get("version") == body.version for r in record.data.get("rows", [])):
        raise HTTPException(422, "所选证据未包含该版本")
    from packages.governance.quality import evaluate_gate
    records = (await db.scalars(select(PlatformEvidence).where(
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "version_arena")
        .order_by(PlatformEvidence.created_at.desc()).limit(1000))).all()
    matching = [r for r in records if r.data.get("agent_id") == body.agent_id]
    decision = evaluate_gate(matching, body.version)
    passed = decision["passed"]
    result = evidence(db, user, "release_gate", {"agent_id": body.agent_id, "version": body.version,
                                                "source": record.id, **decision})
    await db.commit()
    return {"id": result.id, **decision}


@router.get("/evidence")
async def list_evidence(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    admin(user)
    rows = (await db.scalars(select(PlatformEvidence).where(PlatformEvidence.tenant_id == user.tenant_id)
        .order_by(PlatformEvidence.created_at.desc()).limit(100))).all()
    return {"items": [{"id": r.id, "kind": r.kind, "data": r.data, "created_at": r.created_at} for r in rows]}


@router.get("/operations")
async def operations(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from sqlalchemy import func
    from packages.governance.automation import settings
    from packages.governance.quality import recommend_models
    admin(user)
    enabled, interval, limit = settings()
    now = await db.scalar(select(func.now()))
    groups = (await db.execute(select(WorkflowRun.status, func.count()).where(
        WorkflowRun.tenant_id == user.tenant_id).group_by(WorkflowRun.status))).all()
    expired = await db.scalar(select(func.count()).select_from(WorkflowRun).where(
        WorkflowRun.tenant_id == user.tenant_id, WorkflowRun.status == "running",
        WorkflowRun.lease_until < now))
    records = (await db.scalars(select(PlatformEvidence).where(
        PlatformEvidence.tenant_id == user.tenant_id,
        PlatformEvidence.kind.in_(["regression", "auto_attempt", "model_arena", "release_gate"]))
        .order_by(PlatformEvidence.created_at.desc()).limit(1000))).all()
    pending = sum(r.kind == "regression" and r.data.get("state") == "pending" for r in records)
    attempts = [{"id":r.id, "created_at":r.created_at, **r.data} for r in records
                if r.kind == "auto_attempt"][:20]
    return {"automation":{"enabled":enabled, "interval_seconds":interval, "limit_per_tenant":limit},
            "workflow_counts":dict(groups), "expired_leases":expired or 0,
            "pending_in_recent_evidence":pending, "attempts":attempts,
            "model_recommendation":recommend_models([r for r in records if r.kind == "model_arena"])}


@router.post("/regressions")
async def regressions(user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    admin(user)
    rows = (await db.scalars(select(PlatformEvidence).where(PlatformEvidence.tenant_id == user.tenant_id,
        PlatformEvidence.kind.in_(["model_arena", "version_arena"])).order_by(PlatformEvidence.created_at.desc()).limit(100))).all()
    before = len((await db.scalars(select(PlatformEvidence.id).where(
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "regression"))).all())
    for row in rows:
        await collect_failures(db, user, row.id, row.data["rows"],
                               "model" if row.kind == "model_arena" else "version", None)
    await db.commit()
    after = len((await db.scalars(select(PlatformEvidence.id).where(
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "regression"))).all())
    return {"created": after - before}


async def collect_failures(db, user, source, rows, kind, fixture):
    """Collect reviewable cases automatically. Raw text is stored only with explicit opt-in."""
    from sqlalchemy import text
    lock = int.from_bytes(hashlib.sha256(("regression:" + user.tenant_id).encode()).digest()[:8], "big", signed=True)
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock})
    existing = set((await db.scalars(select(PlatformEvidence.fingerprint).where(
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "regression"))).all())
    for row in rows:
        assertion = row.get("checks") or {}
        if row["status"] == "completed" and assertion.get("matched", 0) == assertion.get("total", 0):
            continue
        variant = row.get("model", row.get("version"))
        identity = {"kind": kind, "variant": variant, "fixture": fixture} if fixture else {
            "source": source, "kind": kind, "variant": variant}
        fingerprint = hashlib.sha256(connectors.encoded(identity)).hexdigest()
        if fingerprint in existing:
            continue
        data = {"source": source, "variant": variant, "target_kind": kind, "review_required": True,
                "state": "pending", "fixture": fixture}
        candidate = evidence(db, user, "regression", data)
        candidate.fingerprint = fingerprint
        existing.add(fingerprint)


class ReviewCase(Body):
    approve: bool
    expected: list[str] = Field(default_factory=list, max_length=10)
    plan: workflows.Plan | None = None


@router.post("/regressions/{rid}/review")
async def review_case(rid: str, body: ReviewCase, user: Principal = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)):
    admin(user)
    checks("", body.expected)
    if body.approve:
        from packages.governance.fixture_safety import check_fixture
        check_fixture({"expected":body.expected, "plan":body.plan.model_dump() if body.plan else None})
    row = await db.scalar(select(PlatformEvidence).where(PlatformEvidence.id == rid,
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "regression").with_for_update())
    if not row:
        raise HTTPException(404, "回归候选不存在")
    if row.data.get("state") != "pending":
        raise HTTPException(409, "候选已审核")
    data = dict(row.data)
    if body.approve and data.get("target_kind") == "workflow":
        if not body.plan:
            raise HTTPException(422, "请提供经过脱敏和授权的回归计划")
        await workflows.pin(db, user, body.plan)
        data["fixture"] = {"plan": body.plan.model_dump()}
    elif body.approve and (not data.get("fixture") or not body.expected):
        raise HTTPException(422, "可运行候选需要已授权保存的样本和预期答案")
    elif data.get("fixture"):
        data["fixture"] = dict(data["fixture"], expected=body.expected)
    row.data = data | {"state": "approved" if body.approve else "rejected", "review_required": False,
                       "reviewer": user.user_id}
    await db.commit()
    return {"id": rid, "state": row.data["state"]}


@router.post("/regressions/{rid}/run")
async def run_case(rid: str, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    admin(user)
    row = await db.scalar(select(PlatformEvidence).where(PlatformEvidence.id == rid,
        PlatformEvidence.tenant_id == user.tenant_id, PlatformEvidence.kind == "regression"))
    if not row or row.data.get("state") != "approved" or not row.data.get("fixture"):
        raise HTTPException(409, "请先审核可运行样本")
    fixture = row.data["fixture"]
    from packages.governance.fixture_safety import check_fixture
    check_fixture(fixture)
    if row.data["target_kind"] == "workflow":
        job = await workflows.enqueue(db, user, workflows.Plan.model_validate(fixture["plan"]))
        result = evidence(db, user, "regression_run", {"case_id": rid, "run_id": job.id, "status": "queued"})
        await db.commit()
        return {"id": result.id, "status": "queued", "run_id": job.id}
    variant = row.data["variant"]
    if row.data["target_kind"] == "model":
        result = await model_gateway.generate(user, fixture["text"], alias=variant, max_tokens=fixture["max_tokens"])
        answer, status = result["answer"], "completed"
    else:
        from packages.governance import assets
        from packages.governance.asset_runtime import prepare_nodes, run_nodes, check_refs
        await assets.load(db, user, fixture["agent_id"])
        release = await assets.release_at(db, fixture["agent_id"], variant)
        definition = assets.config(release)
        if await assets.validate(db, user, definition) != release.definition:
            raise HTTPException(409, "能力配置已变更")
        if definition.model or any(t.startswith("public_") for t in definition.tools):
            raise HTTPException(422, "请使用独立模型对照")
        nodes = await prepare_nodes(user, fixture["text"], definition)
        await db.commit()
        outcome, refs, answer = await run_nodes(user, fixture["text"], nodes, definition,
                                                release.definition.get("skill_sha256"), custom_hashes=release.definition.get("custom_skill_hashes"))
        await check_refs(db, user, refs)
        status = outcome["status"]
    assertion = checks(answer, fixture["expected"])
    passed = status == "completed" and assertion["matched"] == assertion["total"] and assertion["total"] > 0
    result = evidence(db, user, "regression_run", {"case_id": rid, "passed": passed, "checks": assertion})
    await db.commit()
    return {"id": result.id, "passed": passed, "checks": assertion}


@router.get("/budget")
async def budget(user: Principal = Depends(get_current_user)):
    admin(user)
    import os
    import time
    import redis.asyncio as redis
    configured = model_gateway.policies()
    if not any(user.tenant_id in p.tenants for p in configured.values()):
        return {"configured": False, "models": []}
    rpm, daily = model_gateway.tenant_limits(user.tenant_id, configured)
    day = str(int(time.time()) // 86400)
    root = model_gateway.tenant_prefix(user.tenant_id)
    rows = [(k,p) for k,p in configured.items() if user.tenant_id in p.tenants]
    keys = [root + ":d:" + day] + [model_gateway.key_prefix(user.tenant_id, k) + ":d:" + day for k,_ in rows]
    try:
        async with redis.from_url(os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2) as client:
            values = await client.mget(keys)
    except Exception:
        raise HTTPException(503, "预算服务暂不可用") from None
    return {"configured": True, "rpm": rpm, "daily_micro_usd": daily, "reserved_micro_usd": int(values[0] or 0),
            "models": [{"id": k, "rpm": p.rpm, "daily_micro_usd": p.daily_micro_usd,
                        "reserved_micro_usd": int(v or 0)} for (k,p),v in zip(rows,values[1:])]}


class SkillBody(Body):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    instructions: str = Field(min_length=1, max_length=8000)
    users: list[str] = Field(default_factory=list, max_length=50)
    roles: list[str] = Field(default_factory=list, max_length=30)
    enabled: bool = True
    revision: int | None = Field(default=None, ge=1)


def skill_view(row, manage=False):
    result = {"id": row.id, "name": row.name, "description": row.description,
              "revision": row.revision, "enabled": row.enabled}
    if manage:
        result.update(instructions=row.instructions, users=row.audience.get("users", []),
                      roles=row.audience.get("roles", []))
    return result


@router.get("/skills")
async def skills(usable: bool = False, user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from packages.governance.custom_skills import allowed
    from packages.governance.platform_models import CustomSkill
    rows = (await db.scalars(select(CustomSkill).where(CustomSkill.tenant_id == user.tenant_id)
                             .order_by(CustomSkill.created_at.desc()))).all()
    manage = "iam:manage" in user.permissions
    return {"items": [skill_view(r, manage and not usable) for r in rows
                      if allowed(r, user) or (manage and not usable)]}


async def validate_skill_audience(db, user, body):
    from packages.database.models import User, Role, UserRole
    people = set((await db.scalars(select(User.id).where(User.tenant_id == user.tenant_id, User.is_active))).all())
    roles = set((await db.scalars(select(UserRole.role_code).join(User, User.id == UserRole.user_id)
                                 .where(User.tenant_id == user.tenant_id))).all())
    if set(body.users) - people or set(body.roles) - roles:
        raise HTTPException(422, "授权对象不存在")


@router.post("/skills", status_code=201)
async def create_skill(body: SkillBody, request: Request, user: Principal = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    from packages.governance.platform_models import CustomSkill
    admin(user)
    await validate_skill_audience(db, user, body)
    row = CustomSkill(id=uuid4().hex, tenant_id=user.tenant_id, owner=user.user_id, name=body.name,
                      description=body.description, instructions=body.instructions,
                      audience={"users":body.users,"roles":body.roles}, enabled=body.enabled, revision=1)
    db.add(row)
    IamService(db)._audit(user, "skill.create", "skill", row.id, {}, request.state.request_id)
    await db.commit()
    return skill_view(row, True)


@router.put("/skills/{rid}")
async def update_skill(rid: str, body: SkillBody, request: Request, user: Principal = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    from packages.governance.platform_models import CustomSkill
    admin(user)
    await validate_skill_audience(db, user, body)
    row = await db.scalar(select(CustomSkill).where(CustomSkill.id == rid,
        CustomSkill.tenant_id == user.tenant_id).with_for_update())
    if not row:
        raise HTTPException(404, "Skill 不存在")
    if body.revision != row.revision:
        raise HTTPException(409, "Skill 已变更，请刷新")
    row.name, row.description, row.instructions = body.name, body.description, body.instructions
    row.audience, row.enabled = {"users":body.users,"roles":body.roles}, body.enabled
    row.revision += 1
    IamService(db)._audit(user, "skill.update", "skill", rid, {"revision":row.revision}, request.state.request_id)
    await db.commit()
    return skill_view(row, True)


@router.delete("/skills/{rid}")
async def disable_skill(rid: str, request: Request, user: Principal = Depends(get_current_user),
                        db: AsyncSession = Depends(get_db)):
    from packages.governance.platform_models import CustomSkill
    admin(user)
    row = await db.scalar(select(CustomSkill).where(CustomSkill.id == rid,
        CustomSkill.tenant_id == user.tenant_id).with_for_update())
    if not row:
        raise HTTPException(404, "Skill 不存在")
    row.enabled, row.revision = False, row.revision + 1
    IamService(db)._audit(user, "skill.disable", "skill", rid, {}, request.state.request_id)
    await db.commit()
    return {"id":rid,"enabled":False}


class RegistrationUpdate(Body):
    users: list[str] = Field(default_factory=list, max_length=50)
    roles: list[str] = Field(default_factory=list, max_length=30)
    enabled: bool
    revision: int = Field(ge=1)


@router.put("/registrations/{rid}")
async def update_registration(rid: str, body: RegistrationUpdate, request: Request,
                              user: Principal = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from packages.database.models import User, UserRole
    admin(user)
    row = await db.scalar(select(CapabilityRegistration).where(CapabilityRegistration.id == rid,
        CapabilityRegistration.tenant_id == user.tenant_id).with_for_update())
    if not row:
        raise HTTPException(404, "能力不存在")
    if row.definition.get("revision", 1) != body.revision:
        raise HTTPException(409, "能力授权已变化，请刷新")
    people = set((await db.scalars(select(User.id).where(User.tenant_id == user.tenant_id, User.is_active))).all())
    roles = set((await db.scalars(select(UserRole.role_code).join(User, User.id == UserRole.user_id)
                                 .where(User.tenant_id == user.tenant_id))).all())
    if set(body.users) - people or set(body.roles) - roles:
        raise HTTPException(422, "授权对象不存在")
    if body.enabled:
        p = connectors.provider_for(row.provider, user.tenant_id)
        item = next((i for i in await connectors.discover(p,user) if i["name"] == row.capability), None)
        if not item or connectors.digest(p, row.capability, item["schema"]) != row.digest:
            raise HTTPException(409, "连接器结构已变化，请重新注册")
    row.definition = dict(row.definition, users=body.users, roles=body.roles, revision=body.revision+1)
    row.enabled = body.enabled
    IamService(db)._audit(user, "connector.update", "capability", rid, {"revision":body.revision+1}, request.state.request_id)
    await db.commit()
    return registration(row)
