"""Versioned knowledge libraries, separate from legacy catalog imports."""
import asyncio
import hashlib
import time
from collections import defaultdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import and_, func, null, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from packages.database.models import AssetFile, AssetFileVersion, User
from packages.database.session import get_db
from packages.knowledge import milvus_store, multimodal, pipeline, qwen_embedding
from packages.knowledge.library_access import (
    audit, can_write, capabilities, directory, get_base, missing, require_read,
    scope, subjects, visible_docs,
)
from packages.knowledge.library_models import (
    Department, Document, Event, Library, Passage, Revision, now, uid,
)
from packages.security.auth import get_current_user
from packages.services.user_service import Principal, UserService
from packages.services.file_service import FileService, FileServiceError
from packages.storage.file_security import (
    FileValidationError, MAX_BYTES_BY_KIND, safe_content_disposition, sniff_and_validate,
)
from packages.storage.object_store import ObjectStore, get_object_store
from packages.storage import ooxml


def private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/v1/knowledge/bases", tags=["知识库管理"],
                   dependencies=[Depends(private)])
DB = Annotated[AsyncSession, Depends(get_db)]
Actor = Annotated[Principal, Depends(get_current_user)]
Store = Annotated[ObjectStore, Depends(get_object_store)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                       max_length=100, pattern=r"^[^\x00-\x1f]+$")]
Strategy = Literal["parent_child", "semantic", "sentence", "rule", "fixed_token"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Rename(Input):
    name: Name


class VectorConfig(Input):
    database: str = Field(default="default", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    index_type: Literal["HNSW", "AUTOINDEX"] = "HNSW"
    m: int = Field(default=16, ge=4, le=64)
    ef_construction: int = Field(default=200, ge=8, le=2048)
    ef: int = Field(default=64, ge=1, le=2048)

    @model_validator(mode="after")
    def validate_hnsw(self):
        if self.index_type == "HNSW" and self.ef_construction < self.m:
            raise ValueError("efConstruction 不能小于 M")
        return self


class Create(Rename):
    model: Literal["BAAI/bge-small-zh-v1.5", "text-embedding-v4"] = "BAAI/bge-small-zh-v1.5"
    allow_external: bool = False
    vector_store: Literal["postgres", "milvus"] = "postgres"
    vector_config: VectorConfig = Field(default_factory=VectorConfig)


class VectorSettings(Input):
    revision: int
    vector_store: Literal["postgres", "milvus"]
    vector_config: VectorConfig


class Rule(Input):
    document_id: str | None = None
    kind: Literal["user", "role", "department"]
    subject: Name
    effect: Literal["allow", "deny"]
    actions: list[Literal["read", "publish", "evaluate"]] = Field(default_factory=lambda: ["read"],
                                                                 min_length=1, max_length=3)


class Attributes(Input):
    revision: int
    classification: int = Field(ge=0, le=3)
    allowed_departments: list[str] = Field(default_factory=list, max_length=200)
    expires_at: datetime | None = None
    allow_external: bool = False


class Policy(Input):
    revision: int
    rules: list[Rule] = Field(max_length=500)


class Team(Input):
    id: str | None = None
    name: Name = Field(max_length=80)
    members: list[str] = Field(max_length=2000)


class Selection(Input):
    expected: int = Field(gt=0)
    version: int = Field(gt=0)


class Rebuild(Selection):
    size: int
    overlap: int
    strategy: Strategy
    edits: dict[Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,3})$")],
                Annotated[str, Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")]] = Field(
                    default_factory=dict, max_length=2048)
    reason: str = Field(max_length=300, pattern=r"^[^\x00]*$")


class Query(Input):
    query: str = Field(min_length=1, max_length=512, pattern=r"^[^\x00]+$")
    top_k: int = Field(default=5, ge=1, le=20)
    recall_k: int = Field(default=20, ge=1, le=100)
    mode: Literal["hybrid", "keyword", "vector"] = "hybrid"
    rerank: bool = True
    generate: bool = False
    include_images: bool = False
    expected_ids: list[str] | None = Field(None, min_length=1, max_length=100)


def split_config(base, size, overlap, strategy):
    if not 100 <= size <= 1500 or not 0 <= overlap <= size // 2:
        raise HTTPException(422, "切片长度需在 100 至 1500 字，重叠长度不得超过一半")
    return dict(size=size, overlap=overlap, strategy=strategy, model=base.model)


def version_info(v, manage):
    info = dict(version=v.version, filename=v.filename, created_at=v.created_at,
                status=v.status, count=v.count)
    if manage:
        return dict(**info, **v.config, author=v.author, steps=v.steps, error=v.error,
                    edits=v.edits, reason=v.reason, parent=v.parent)
    return dict(**info, author="", steps=[], error="", edits={}, reason="")


async def describe(db, base, user, identities, detail=False):
    docs = await visible_docs(db, base, user, identities)
    caps = capabilities(base, user, identities)
    manage = caps["write"] or caps["publish"] or caps["manage_acl"]
    owner = await db.scalar(select(User.username).where(User.id == base.owner_id))
    result = dict(id=base.id, name=base.name, owner=owner, model=base.model,
                  manage=manage, updated_at=base.updated_at, count=len(docs), failed=0,
                  capabilities=caps, classification=base.classification,
                  allowed_departments=base.allowed_departments, expires_at=base.expires_at,
                  allow_external=base.allow_external, qwen_configured=qwen_embedding.configured(),
                  vector_store=base.vector_store, vector_config=base.vector_config, revision=base.revision,
                  milvus_configured=milvus_store.configured(),
                  generation_available=base.allow_external and multimodal.generation_enabled(),
                  vision_enabled=base.allow_external and multimodal.answer_vision_enabled(),
                  visibility=("私有" if not base.rules else "已授权") if manage
                  else ("已授权" if scope(base, user, identities).whole else "部分文档"))
    if not detail:
        if manage:
            result["failed"] = await db.scalar(select(func.count()).select_from(Revision)
                .join(Document).where(Document.library_id == base.id, ~Document.removed,
                                     Revision.version == Document.latest, Revision.status == "failed"))
        return result
    versions = defaultdict(list)
    stmt = select(Revision).join(Document).where(Document.id.in_([d.id for d in docs]))
    if not caps["review"]:
        stmt = stmt.where(Revision.version == Document.active, Revision.status == "published")
    for v in await db.scalars(stmt.order_by(Revision.version.desc())):
        versions[v.document_id].append(version_info(v, caps["review"]))
    result["documents"] = []
    for doc in docs:
        items = versions[doc.id]
        if items:
            latest = items[0]
            result["failed"] += int(latest["status"] == "failed")
            result["documents"].append(dict(id=doc.id, name=latest["filename"], active=doc.active,
                latest=latest["version"], status=latest["status"], versions=items, updated_at=doc.updated_at))
    return result


@router.get("")
async def catalog(db: DB, user: Actor):
    require_read(user)
    identities = await subjects(db, user)
    items = []
    for base in await db.scalars(select(Library).where(
        Library.tenant_id == user.tenant_id, ~Library.removed).order_by(Library.updated_at.desc())):
        visibility = scope(base, user, identities)
        if not visibility.whole and not visibility.granted and not capabilities(base, user, identities)["manage_acl"]:
            continue
        try:
            items.append(await describe(db, base, user, identities))
        except HTTPException as e:
            if e.status_code != 404:
                raise
    return dict(items=items, can_create=can_write(user),
                milvus_configured=milvus_store.configured(),
                can_enable_external="knowledge:manage_acl" in user.permissions)


@router.post("", status_code=201)
async def create(body: Create, db: DB, user: Actor):
    if not can_write(user):
        raise HTTPException(403, "需要知识库写入、文件读写和 Agent 调用权限")
    if body.allow_external and "knowledge:manage_acl" not in user.permissions:
        raise HTTPException(403, "允许模型外发需要知识库策略管理权限")
    if body.model == "text-embedding-v4" and not body.allow_external:
        raise HTTPException(422, "使用千问嵌入前请授权向配置的模型网关发送文本")
    if body.vector_store == "milvus" and not milvus_store.configured():
        raise HTTPException(422, "请先配置 Milvus 服务地址")
    base = Library(tenant_id=user.tenant_id, owner_id=user.user_id,
                   classification=min(1, user.knowledge_clearance), **body.model_dump())
    db.add(base)
    await db.flush()
    audit(db, base, user, "create", model=base.model)
    await db.commit()
    return await describe(db, base, user, set())


@router.put("/{base_id}/vector-store")
async def set_vector_store(base_id: str, body: VectorSettings, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    if base.revision != body.revision:
        raise HTTPException(409, "知识库设置已变化，请刷新")
    if await db.scalar(select(Document.id).where(Document.library_id == base.id).limit(1)):
        raise HTTPException(409, "已有文档的知识库需新建后重新建库，避免混用索引")
    if body.vector_store == "milvus" and not milvus_store.configured():
        raise HTTPException(422, "请先配置 Milvus 服务地址")
    base.vector_store = body.vector_store
    base.vector_config = body.vector_config.model_dump()
    base.revision += 1
    audit(db, base, user, "vector_store", **body.model_dump(exclude={"revision"}))
    await db.commit()
    return {"revision": base.revision}


@router.post("/{base_id}/vector-store/test")
async def test_vector_store(base_id: str, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    if base.vector_store != "milvus":
        raise HTTPException(422, "当前知识库未选择 Milvus")
    try:
        store = milvus_store.MilvusStore(base.id, base.vector_config)
        await db.commit()
        await asyncio.to_thread(store.test)
    except milvus_store.MilvusUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    return {"connected": True}


@router.get("/{base_id}")
async def detail(base_id: str, db: DB, user: Actor):
    base = await get_base(db, user, base_id)
    return await describe(db, base, user, await subjects(db, user), True)


@router.patch("/{base_id}")
async def rename(base_id: str, body: Rename, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    audit(db, base, user, "rename", before=base.name, after=body.name)
    base.name = body.name
    await db.commit()
    return {"name": base.name}


@router.delete("/{base_id}")
async def deactivate(base_id: str, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    base.removed = True
    audit(db, base, user, "deactivate")
    await db.commit()
    return {"removed": True}


@router.get("/{base_id}/access")
async def access(base_id: str, db: DB, user: Actor):
    base = await get_base(db, user, base_id, action="manage_acl")
    return await directory(db, base, user)


@router.put("/{base_id}/access")
async def set_access(base_id: str, body: Policy, db: DB, user: Actor):
    base = await get_base(db, user, base_id, action="manage_acl")
    if body.revision != base.revision:
        raise HTTPException(409, "授权规则已变更，请刷新后再保存")
    options = await directory(db, base, user)
    choices = {k: {i["id"] for i in options[k + "s"]} for k in ("user", "role", "department")}
    docs = set(await db.scalars(select(Document.id).where(
        Document.library_id == base.id, ~Document.removed)))
    seen = set()
    for rule in body.rules:
        if rule.document_id and set(rule.actions) != {"read"}:
            raise HTTPException(422, "发布和评估委派仅支持整个知识库")
        if len(set(rule.actions)) != len(rule.actions):
            raise HTTPException(422, "权限动作不能重复")
        key = rule.kind, rule.subject, rule.document_id
        if key in seen:
            raise HTTPException(422, "同一对象、范围只能设置一条授权规则")
        seen.add(key)
        if (rule.subject not in choices[rule.kind] or
                (rule.document_id is not None and rule.document_id not in docs)):
            raise HTTPException(422, "授权对象或文档不在当前范围")
    base.rules = [r.model_dump() for r in body.rules]
    base.revision += 1
    audit(db, base, user, "permissions", rules=base.rules, revision=base.revision)
    await db.commit()
    return dict(revision=base.revision)


@router.put("/{base_id}/attributes")
async def set_attributes(base_id: str, body: Attributes, db: DB, user: Actor):
    from packages.knowledge.library_access import departments
    base = await get_base(db, user, base_id, action="manage_acl")
    if body.revision != base.revision:
        raise HTTPException(409, "属性策略已变更，请刷新")
    if body.classification > user.knowledge_clearance:
        raise HTTPException(403, "不能设置高于本人密级的知识库")
    if body.expires_at and body.expires_at.tzinfo is None:
        raise HTTPException(422, "有效期必须包含时区")
    valid = {d.id for d in await departments(db, user.tenant_id)}
    if set(body.allowed_departments) - valid:
        raise HTTPException(422, "部门不在当前租户")
    before = dict(classification=base.classification, allowed_departments=base.allowed_departments,
                  expires_at=base.expires_at.isoformat() if base.expires_at else None,
                  allow_external=base.allow_external)
    base.classification = body.classification
    base.allowed_departments = sorted(set(body.allowed_departments))
    base.expires_at, base.allow_external = body.expires_at, body.allow_external
    base.revision += 1
    audit(db, base, user, "attributes", before=before, after=body.model_dump(mode="json"))
    await db.commit()
    return dict(revision=base.revision)


@router.put("/{base_id}/departments")
async def team(base_id: str, body: Team, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    if "iam:manage" not in user.permissions:
        raise HTTPException(403, "只有租户权限管理员可以维护部门成员")
    members = set(body.members)
    if members - set(await db.scalars(select(User.id).where(
            User.tenant_id == user.tenant_id, User.is_active))):
        raise HTTPException(422, "成员无效")
    if body.id is None:
        item = Department(id=uid(), tenant_id=user.tenant_id)
        db.add(item)
    else:
        item = await db.scalar(select(Department).where(
            Department.id == body.id, Department.tenant_id == user.tenant_id).with_for_update())
        if not item:
            raise missing()
    item.name, item.members = body.name, sorted(members)
    audit(db, base, user, "department", department=item.id, members=item.members, name=item.name)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "该部门名称已使用") from None
    return dict(id=item.id)


async def document(db, base, doc_id, expected=None):
    doc = await db.scalar(select(Document).where(
        Document.id == doc_id, Document.library_id == base.id, ~Document.removed))
    if not doc:
        raise missing()
    if expected is not None and doc.latest != expected:
        raise HTTPException(409, "文档已有新版本，请刷新后再操作")
    return doc


async def revision(db, doc, number):
    v = await db.scalar(select(Revision).where(
        Revision.document_id == doc.id, Revision.version == number))
    if not v:
        raise missing()
    return v


async def enqueue(db, base, doc, user, action, **values):
    if doc.latest and (await revision(db, doc, doc.latest)).status in ("queued", "running"):
        raise HTTPException(409, "当前文档正在建库，请等待完成")
    doc.latest += 1
    doc.updated_at = now()
    item = Revision(id=uid(), document_id=doc.id, version=doc.latest,
                    author=user.username, **values)
    db.add(item)
    audit(db, base, user, action, document_id=doc.id, version=doc.latest,
          job=item.id, parent=item.parent, digest=item.digest)
    await db.commit()
    return dict(document_id=doc.id, version=doc.latest, job=item.id)


DOC = "/{base_id}/documents/{document_id}"


@router.post("/{base_id}/documents", status_code=202)
async def upload(base_id: str, file: UploadFile, db: DB, user: Actor, store: Store,
                 document_id: str | None = Form(None), expected: int | None = Form(None),
                 size: int = Form(500), overlap: int = Form(50), strategy: Strategy = Form("parent_child")):
    started = time.perf_counter()
    base = await get_base(db, user, base_id, write=True)
    settings = split_config(base, size, overlap, strategy)
    data = await file.read(MAX_BYTES_BY_KIND["document"] + 1)
    try:
        info = await asyncio.to_thread(sniff_and_validate, file.filename or "", data, file.content_type)
    except FileValidationError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    if info.media_kind not in ("text", "document", "image"):
        raise HTTPException(415, "仅支持 TXT、Markdown、CSV、JSON、PDF 和图片")
    if info.media_kind == "image" and len(data) > multimodal.MAX_IMAGE:
        raise HTTPException(413, "知识库图片不得超过 5 MiB")
    if document_id:
        if expected is None:
            raise HTTPException(422, "替换需要提供当前版本")
        doc = await document(db, base, document_id, expected)
        if (await revision(db, doc, doc.latest)).status in ("queued", "running"):
            raise HTTPException(409, "请等待当前建库任务完成")
        if not await asset_available(db, await revision(db, doc, doc.latest), user.tenant_id):
            raise HTTPException(409, "原件已归档或不可用")
    else:
        doc = Document(id=uid(), library_id=base.id, latest=0)
        db.add(doc)
    duplicate = await db.scalar(select(Revision.id).join(Document).where(
        Document.library_id == base.id, ~Document.removed,
        Revision.version == Document.latest, Revision.digest == info.sha256))
    if duplicate:
        raise HTTPException(409, "已有相同内容，请在原文档上重建或重试")
    await db.flush()
    previous = await revision(db, doc, doc.latest) if doc.latest else None
    try:
        asset, asset_version = await FileService(db, store).upload(
            user, project_id=f"kb-{base.id}", raw_filename=info.filename, data=data,
            declared_mime=info.mime_type, file_id=previous.asset_file_id if previous else None,
            publish=True, knowledge=True,
        )
    except FileServiceError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    except Exception:
        raise HTTPException(502, "原件写入失败，请检查文件存储") from None
    key = asset_version.object_key
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    return await enqueue(db, base, doc, user, "replace" if document_id else "upload",
        parent=doc.latest or None, filename=info.filename, object_key=key, mime=info.mime_type,
        asset_file_id=asset.id, asset_version=asset_version.version,
        digest=info.sha256, config=settings, reason="整份替换" if document_id else "首次上传",
        steps=[dict(name="上传校验", status="done", ms=elapsed, detail=f"{len(data)} B · SHA-256")])


@router.get(DOC + "/versions/{version}/chunks")
async def chunks(base_id: str, document_id: str, version: int, db: DB, user: Actor):
    base = await get_base(db, user, base_id, action="review")
    doc = await document(db, base, document_id)
    item = await revision(db, doc, version)
    if not await asset_available(db, item, user.tenant_id):
        raise HTTPException(409, "原件已归档或不可用")
    rows = await db.execute(select(Passage.position, Passage.page, Passage.text, Passage.original)
                           .where(Passage.revision_id == item.id).order_by(Passage.position))
    return {"items": [dict(index=r.position, page=r.page, text=r.text, original=r.original)
                      for r in rows]}


@router.get(DOC + "/versions/{version}/file")
async def original(base_id: str, document_id: str, version: int, db: DB, user: Actor, store: Store):
    base = await get_base(db, user, base_id, action="review")
    doc = await document(db, base, document_id)
    item = await revision(db, doc, version)
    if not await asset_available(db, item, user.tenant_id):
        raise HTTPException(409, "原件已归档或不可用")
    try:
        data = await asyncio.to_thread(store.read_bytes, item.object_key)
    except Exception:
        raise HTTPException(502, "无法获取原件") from None
    if hashlib.sha256(data).hexdigest() != item.digest:
        raise HTTPException(409, "原件摘要校验失败")
    audit(db, base, user, "download", document_id=doc.id, version=version)
    await db.commit()
    return Response(data, media_type=item.mime, headers={
        "Content-Disposition": safe_content_disposition(item.filename),
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get(DOC + "/versions/{version}/preview")
async def office_preview(base_id: str, document_id: str, version: int, db: DB, user: Actor, store: Store):
    base = await get_base(db, user, base_id, action="review")
    doc = await document(db, base, document_id)
    item = await revision(db, doc, version)
    if not await asset_available(db, item, user.tenant_id):
        raise HTTPException(409, "原件已归档或不可用")
    if item.mime not in (ooxml.DOCX, ooxml.XLSX):
        raise HTTPException(415, "仅支持 Office 文本预览")
    def extract():
        from itertools import islice
        data = store.read_bytes(item.object_key)
        if len(data) > 20 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != item.digest:
            raise ValueError("原件校验失败")
        return [p[:100000] for p in islice(ooxml.pages(data, item.mime), 30)]
    try:
        pages = await asyncio.to_thread(extract)
    except (ValueError, KeyError):
        raise HTTPException(422, "文档损坏或无法安全预览") from None
    return {"pages": pages}


@router.post(DOC + "/rebuild", status_code=202)
async def rebuild(base_id: str, document_id: str, body: Rebuild, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    doc = await document(db, base, document_id, body.expected)
    old = await revision(db, doc, body.version)
    if not await asset_available(db, old, user.tenant_id):
        raise HTTPException(409, "原件已归档或不可用")
    settings = split_config(base, body.size, body.overlap, body.strategy)
    if body.edits and settings != old.config:
        raise HTTPException(409, "调整切分规则后请先重新生成切片，再根据新位置修订")
    if (body.edits or old.edits) and not body.reason:
        raise HTTPException(422, "请填写修订或取消修订的原因")
    source = old
    if old.status == "failed" and body.edits:
        if not old.parent or old.edits != body.edits:
            raise HTTPException(409, "请先完成一次成功的切分")
        source = await revision(db, doc, old.parent)
    if any(int(i) >= source.count for i in body.edits):
        raise HTTPException(422, "请按当前版本的切片编号修订")
    return await enqueue(db, base, doc, user, "revise" if body.edits else "rebuild",
        parent=source.version, filename=old.filename, object_key=old.object_key, mime=old.mime,
        asset_file_id=old.asset_file_id, asset_version=old.asset_version,
        digest=old.digest, config=settings, edits=body.edits, reason=body.reason or "重建索引")


@router.post(DOC + "/publish")
async def publish(base_id: str, document_id: str, body: Selection, db: DB, user: Actor):
    base = await get_base(db, user, base_id, action="publish")
    doc = await document(db, base, document_id, body.expected)
    item = await revision(db, doc, body.version)
    if not await asset_available(db, item, user.tenant_id):
        raise HTTPException(409, "原件已归档或不可用")
    if doc.active == item.version:
        return dict(active=doc.active)
    if item.status not in ("draft", "archived") or not item.count:
        raise HTTPException(409, "该版本未完成构建，暂不可发布")
    if item.status == "draft" and item.version != doc.latest:
        raise HTTPException(409, "该草稿已被后续版本替代，请基于它重建")
    if doc.active:
        previous = await revision(db, doc, doc.active)
        previous.status = "archived"
    audit(db, base, user, "rollback" if item.status == "archived" else "publish",
          document_id=doc.id, previous=doc.active, version=item.version)
    doc.active, doc.updated_at, item.status = item.version, now(), "published"
    await db.commit()
    return dict(active=doc.active)


@router.post(DOC + "/undo-publish")
async def undo_publish(base_id: str, document_id: str, body: Selection, db: DB, user: Actor):
    base = await get_base(db, user, base_id, action="publish")
    doc = await document(db, base, document_id, body.expected)
    if doc.active != body.version:
        raise HTTPException(409, "在线版本已变更，请刷新后重试")
    event = await db.scalar(select(Event).where(Event.library_id == base.id,
        Event.action.in_(["publish", "rollback"]), Event.details["document_id"].as_string() == doc.id)
        .order_by(Event.created_at.desc(), Event.id.desc()).limit(1))
    previous = event.details.get("previous") if event else None
    if not previous or event.details.get("version") != doc.active:
        raise HTTPException(409, "没有可撤销的上一在线版本")
    return await publish(base_id, document_id, Selection(expected=body.expected, version=previous), db, user)


@router.delete(DOC)
async def unlist(base_id: str, document_id: str, db: DB, user: Actor):
    base = await get_base(db, user, base_id, write=True)
    doc = await document(db, base, document_id)
    doc.removed = True
    base.rules = [r for r in base.rules if r["document_id"] != doc.id]
    base.revision += 1
    audit(db, base, user, "unlist", document_id=doc.id)
    await db.commit()
    return {"removed": True}


def evaluate(hits, expected):
    if not expected:
        return None
    gold = set(expected)
    retrieved = {h["document_id"] for h in hits}
    found = len(retrieved & gold)
    return dict(precision=found / max(1, len(retrieved)), recall=found / len(gold),
                mrr=next((1 / i for i, h in enumerate(hits, 1)
                          if h["document_id"] in gold), 0))


async def asset_available(db, item, tenant_id):
    return bool(await db.scalar(select(AssetFile.id).join(
        AssetFileVersion, AssetFileVersion.file_id == AssetFile.id
    ).where(AssetFile.id == item.asset_file_id, AssetFile.tenant_id == tenant_id,
            AssetFile.status == "published", AssetFileVersion.tenant_id == tenant_id,
            AssetFileVersion.version == item.asset_version,
            AssetFileVersion.sha256 == item.digest)))


async def snapshot(db, base, user):
    docs = await visible_docs(db, base, user, await subjects(db, user))
    active_ids = [doc.id for doc in docs if doc.active is not None]
    if not active_ids:
        return {}
    # Batch-check the published asset and pinned digest within the caller's visible scope.
    stmt = (select(Revision.document_id, Revision.version)
            .join_from(Revision, Document, Document.id == Revision.document_id)
            .join(AssetFile, AssetFile.id == Revision.asset_file_id)
            .join(AssetFileVersion, and_(AssetFileVersion.file_id == AssetFile.id,
                                        AssetFileVersion.version == Revision.asset_version))
            .where(Document.id.in_(active_ids), Document.library_id == base.id, ~Document.removed,
                   Revision.version == Document.active, Revision.status == "published",
                   AssetFile.tenant_id == user.tenant_id, AssetFile.status == "published",
                   AssetFileVersion.tenant_id == user.tenant_id, AssetFileVersion.sha256 == Revision.digest))
    return {doc_id: version for doc_id, version in await db.execute(stmt)}


async def visual_evidence(db, store, hits, versions):
    """Read only pinned originals belonging to already authorized search hits."""
    pages = defaultdict(dict)
    for number, hit in enumerate(hits, 1):
        pages[hit["document_id"]].setdefault(hit["page"], number)
    if not pages:
        return []
    items = await db.scalars(select(Revision).where(
        Revision.document_id.in_(pages), Revision.status == "published"))
    sources = [(v.object_key, v.digest, v.mime, pages[v.document_id])
               for v in items if v.version == versions.get(v.document_id)]

    def read():
        images = []
        for key, digest, mime, wanted in sources:
            if not (mime.startswith("image/") or mime == "application/pdf" or mime in (ooxml.DOCX, ooxml.XLSX)):
                continue
            data = store.read_bytes(key)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("原件摘要校验失败")
            if mime.startswith("image/"):
                if len(data) > multimodal.MAX_IMAGE:
                    raise ValueError("图片超过 5 MiB")
                images.append((data, mime, next(iter(wanted.values()))))
            elif mime in (ooxml.DOCX, ooxml.XLSX):
                attachment_page = sum(1 for _ in ooxml.pages(data, mime)) + 1
                if attachment_page in wanted:
                    for image, kind in ooxml.images(data, mime):
                        if len(image) > multimodal.MAX_IMAGE:
                            raise ValueError("图片超过 5 MiB")
                        images.append((image, kind, wanted[attachment_page]))
                        if len(images) >= 4:
                            return images
            else:
                for page, image, kind in multimodal.pdf_images(data):
                    if page in wanted:
                        images.append((image, kind, wanted[page]))
                        if len(images) >= 4:
                            return images
            if len(images) >= 4:
                break
        return images

    await db.commit()
    return await asyncio.to_thread(read)


@router.post("/{base_id}/search")
async def search(base_id: str, body: Query, db: DB, user: Actor, store: Store):
    return await search_library(base_id, body, db, user, store)


async def search_library(base_id, body, db, user, store, *, subject=None, person_field=None, field_overview=False):
    start = time.perf_counter()
    base = await get_base(db, user, base_id)
    policy_revision = base.revision
    caps = capabilities(base, user, await subjects(db, user))
    versions = await snapshot(db, base, user)
    if body.expected_ids and (not caps["evaluate"] or set(body.expected_ids) - versions.keys()):
        raise HTTPException(403, "标注仅适用于本人管理的已发布文档")
    if body.recall_k < body.top_k:
        raise HTTPException(422, "每路召回数不能小于 Top K")
    if ((base.model == "text-embedding-v4" and body.mode != "keyword") or body.generate) and not base.allow_external:
        raise HTTPException(403, "知识库策略禁止向模型网关发送资料")
    if body.generate and not multimodal.generation_enabled():
        raise HTTPException(422, "答案生成模型尚未启用")
    if body.include_images and not (body.generate and multimodal.answer_vision_enabled()):
        raise HTTPException(422, "图片融合需要启用答案生成和视觉模型")
    if not versions:
        raise HTTPException(409, "请先发布至少一份可访问的文档")
    authorized = time.perf_counter()
    local_vectors = base.vector_store == "postgres" and body.mode != "keyword"
    vector_column = Passage.vector if local_vectors else null().label("vector")
    stmt = (select(Revision.document_id, Revision.filename, Revision.version, Revision.id.label("revision_id"),
                   Passage.id.label("passage_id"), Passage.position,
                   Passage.page, Passage.text, Passage.original, vector_column, Passage.context)
            .join_from(Revision, Passage).join(Document, Document.id == Revision.document_id)
            .where(Document.id.in_(versions.keys()), Document.library_id == base.id,
                   ~Document.removed, Revision.version == Document.active, Revision.status == "published")
            .order_by(Document.id, Passage.position).limit(pipeline.MAX_CANDIDATES + 1))
    rows = [dict(document_id=r.document_id, filename=r.filename, version=r.version,
                 revision_id=r.revision_id, passage_id=r.passage_id,
                 index=r.position, page=r.page, text=r.text, original=r.original, vector=r.vector, context=r.context)
            for r in await db.execute(stmt)]
    if len(rows) > pipeline.MAX_CANDIDATES:
        raise HTTPException(413, "可见切片超过 4096 个，请拆分知识库或调整切分规则")
    if {r["document_id"]: r["version"] for r in rows} != versions:
        raise HTTPException(409, "可检索版本变化，请重试")
    if subject:
        from packages.knowledge.pipeline import subject_passages
        rows = subject_passages(rows, subject)
        if person_field:
            from packages.knowledge.person_evidence import field_passages
            rows = field_passages(rows, person_field)
    model = base.model
    vector_source = None
    if base.vector_store == "milvus" and body.mode != "keyword":
        try:
            vector_store = milvus_store.MilvusStore(base.id, base.vector_config)
        except milvus_store.MilvusUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
        tenant = base.tenant_id
        revisions = sorted({r["revision_id"] for r in rows})
        vector_source = lambda vector, limit: vector_store.search(tenant, revisions, vector, limit)
    await db.commit()  # Never retain a DB connection during embedding.
    prepared = time.perf_counter()
    try:
        if subject and person_field and field_overview:
            # The user asked for this field as a whole. Subject and section
            # are the evidence filters; source wording need not repeat the question.
            keys = ("document_id", "filename", "version", "index", "page", "text")
            evidence = [{key: row[key] for key in keys} for row in rows[:body.top_k]]
            result = {"hits": evidence, "candidates": evidence, "answer": "",
                      "steps": [dict(name="按人物字段提取证据", ms=round((time.perf_counter()-prepared)*1000, 3),
                                     detail=f"保留 {len(evidence)} 段与本轮问题对应的资料")]}
        else:
            result = await asyncio.to_thread(pipeline.search, body.query, rows, model, body.top_k,
                                             body.recall_k, body.mode, body.rerank, vector_source)
    except milvus_store.MilvusUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    finished = time.perf_counter()
    user = await UserService(db).get_principal(user.user_id)
    base = await get_base(db, user, base_id)
    caps = capabilities(base, user, await subjects(db, user))
    if base.revision != policy_revision or await snapshot(db, base, user) != versions or (body.expected_ids and not caps["evaluate"]):
        raise HTTPException(409, "权限或内容已变化，请重新检索")
    review_time = time.perf_counter() - finished
    result["answer_mode"] = "extractive"
    result["generation_warning"] = ""
    if body.generate:
        generation_start = time.perf_counter()
        try:
            images = await visual_evidence(db, store, result["hits"], versions) if body.include_images else []
            await db.commit()
            with multimodal.external_access(base.allow_external):
                answer = await asyncio.to_thread(multimodal.synthesize, body.query, result["hits"], images)
            result["answer"] = answer
            result["answer_mode"] = "generated"
        except Exception:
            result["generation_warning"] = "答案生成失败，已保留证据摘录，请检查模型与文件服务。"
        result["steps"].append(dict(name="答案生成", ms=round((time.perf_counter()-generation_start)*1000, 3),
                                   detail=result["generation_warning"] or "已生成并核验引用编号"))
        review_start = time.perf_counter()
        user = await UserService(db).get_principal(user.user_id)
        base = await get_base(db, user, base_id)
        caps = capabilities(base, user, await subjects(db, user))
        if base.revision != policy_revision or not base.allow_external or await snapshot(db, base, user) != versions or (body.expected_ids and not caps["evaluate"]):
            raise HTTPException(409, "权限或内容已变化，请重新检索")
        review_time += time.perf_counter() - review_start
    result["steps"][:0] = [
        dict(name="范围与权限", ms=round((authorized-start)*1000, 3), detail=f"{len(versions)} 份文档"),
        dict(name="读取索引", ms=round((prepared-authorized)*1000, 3), detail=f"{len(rows)} 段")]
    result["steps"].append(dict(name="复核权限与版本", detail="通过",
                                ms=round(review_time * 1000, 3)))
    metrics = evaluate(result["hits"], body.expected_ids)
    total = round((time.perf_counter()-start)*1000, 3)
    event = audit(db, base, user, "search", versions=versions, model=model, metrics=metrics,
                  query=body.query if metrics else None,
                  parameters=body.model_dump(exclude={"query"}), steps=result["steps"], total_ms=total)
    await db.commit()
    return dict(**result, metrics=metrics, total_ms=total, trace_id=event.id)


@router.get("/{base_id}/evaluations")
async def evaluations(base_id: str, db: DB, user: Actor):
    base = await get_base(db, user, base_id, action="evaluate")
    versions = await snapshot(db, base, user)
    stmt = (select(Event).where(Event.library_id == base.id, Event.actor == user.user_id,
                                Event.action == "search", Event.details["query"].as_string().is_not(None))
            .order_by(Event.created_at.desc()).limit(100))
    return {"items": [dict(trace_id=e.id, created_at=e.created_at, **e.details)
                      for e in await db.scalars(stmt)
                      if e.details.get("metrics") and e.details["versions"] == versions]}
