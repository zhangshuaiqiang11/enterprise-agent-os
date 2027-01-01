"""Real PostgreSQL, temporary schema inside one rolled-back transaction."""
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.admin_api.routers.libraries import router
from packages.database import models as m
from packages.database.session import Base, build_database_url, get_db
from packages.knowledge import library_jobs as jobs
from packages.knowledge import multimodal
from packages.knowledge import pipeline, retrieval
from packages.knowledge.library_models import Department, Document, Event, Library, Passage, Revision
from packages.security.auth import get_current_user
from packages.services.user_service import UserService
from packages.services.file_service import FileService, FileServiceError
from packages.storage.object_store import MemoryObjectStore, get_object_store

pytestmark = [pytest.mark.integration, pytest.mark.security]
ROOT = "/api/v1/knowledge/bases"
SPLIT = dict(size=500, overlap=50, strategy="parent_child")


@pytest.fixture
async def workspace(monkeypatch):
    monkeypatch.setattr(pipeline, "_embed", lambda texts, model: (
        retrieval.embed_many(texts, model=retrieval.HASH_MODEL), "测试向量"))
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    name = "kb_test_" + uuid4().hex
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                await conn.execute(text(f'CREATE SCHEMA "{name}"'))
                conn = await conn.execution_options(schema_translate_map={"iam": name})
                tables = [m.Tenant, m.User, m.Role, m.UserRole, m.Permission, m.RolePermission,
                          m.TenantRolePermissionOverride, m.AssetFile, m.AssetFileVersion,
                          m.AssetFileGrant, m.IamAuditLog, Library, Document, Revision, Passage,
                          Department, Event]
                await conn.run_sync(lambda c: Base.metadata.create_all(
                    c, tables=[t.__table__ for t in tables]))
                factory = async_sessionmaker(conn, expire_on_commit=False, autoflush=False,
                                             join_transaction_mode="create_savepoint")
                monkeypatch.setattr(jobs, "SessionLocal", factory)
                async with factory.begin() as db:
                    rights = ["agent:invoke", "file:read", "file:write", "iam:manage",
                              "knowledge:read", "knowledge:write", "knowledge:publish",
                              "knowledge:evaluate", "knowledge:manage_acl"]
                    db.add_all([m.Tenant(id=t, name=t) for t in ("a", "b")])
                    db.add_all([m.Role(code=k, name=k) for k in ("owner", "reader")])
                    db.add_all([m.Permission(code=p, name=p) for p in rights])
                    await db.flush()
                    for u in ("owner", "reader", "other"):
                        db.add(m.User(id=u, username=u, password_hash="unused",
                                      tenant_id="b" if u == "other" else "a"))
                    await db.flush()
                    for u in ("owner", "reader", "other"):
                        db.add(m.UserRole(user_id=u, role_code="owner" if u == "owner" else "reader"))
                    for role, codes in (("owner", rights), ("reader", [*rights[:2], "knowledge:read"])):
                        db.add_all([m.RolePermission(role_code=role, permission_code=p) for p in codes])
                store = MemoryObjectStore()
                app = FastAPI()
                app.include_router(router)
                actor = ["owner"]

                async def db_session():
                    async with factory() as db:
                        yield db

                async def authenticated():
                    async with factory() as db:
                        return await UserService(db).get_principal(actor[0])

                app.dependency_overrides.update({get_db: db_session, get_current_user: authenticated,
                                                 get_object_store: lambda: store})
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://test", trust_env=False) as client:
                    created = await client.post(ROOT, json={"name": "内部报价"})
                    assert created.status_code == 201, created.text
                    yield client, ROOT + "/" + created.json()["id"], actor, store
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


async def upload(client, base, store, value="报价由经理审批", **fields):
    response = await client.post(base + "/documents", data=fields,
                                 files={"file": ("报价.md", value.encode(), "text/markdown")})
    assert response.status_code == 202, response.text
    path = base + "/documents/" + response.json()["document_id"]
    await jobs.index(await jobs.claim(), store)
    return path


async def publish(client, path, version=1, latest=None):
    response = await client.post(path + "/publish",
                                 json={"expected": latest or version, "version": version})
    assert response.status_code == 200, response.text


async def test_version_visibility_revision_and_rollback(workspace):
    c, b, _, store = workspace
    d = await upload(c, b, store)
    doc_id = d.split("/")[-1]
    query = dict(query="报价由谁审批", expected_ids=[doc_id])
    assert (await c.post(b + "/search", json={"query": query["query"]})).status_code == 409
    await publish(c, d)
    assert (await c.post(b + "/search", json=query)).json()["metrics"]["recall"] == 1
    assert len((await c.get(b + "/evaluations")).json()["items"]) == 1
    payload = dict(expected=1, version=1, **SPLIT, edits={"0": "报价由总监审批"}, reason="纠正识别")
    for mistake, status in (({"reason": ""}, 422), ({"size": 200}, 409), ({"expected": 2}, 409)):
        assert (await c.post(d + "/rebuild", json=payload | mistake)).status_code == status
    assert (await c.post(d + "/rebuild", json=payload)).status_code == 202
    job = await jobs.claim()
    assert await jobs.claim() is None
    await jobs.index(job, store)
    chunk = (await c.get(d + "/versions/2/chunks")).json()["items"][0]
    assert "经理" in chunk["original"] and "总监" in chunk["text"]
    assert "经理" in (await c.get(d + "/versions/2/file")).text
    assert "经理" in (await c.post(b + "/search", json=query)).json()["answer"]
    await publish(c, d, 2)
    assert not (await c.get(b + "/evaluations")).json()["items"]
    hit = (await c.post(b + "/search", json=query)).json()["hits"][0]
    assert hit["edited"] and "总监" in hit["text"]
    assert "original" not in hit and "经理" not in hit["text"]
    undone = await c.post(d + "/undo-publish", json={"expected": 2, "version": 2})
    assert undone.status_code == 200, undone.text
    assert undone.json()["active"] == 1
    assert (await c.post(d + "/undo-publish", json={"expected": 2, "version": 2})).status_code == 409
    await publish(c, d, 2)
    await upload(c, b, store, "报价由财务审批", document_id=doc_id, expected=2)
    await publish(c, d, 3)
    assert "财务" in (await c.post(b + "/search", json=query)).json()["answer"]
    await publish(c, d, 1, 3)
    assert "经理" in (await c.post(b + "/search", json=query)).json()["answer"]
    assert (await c.delete(d)).status_code == 200
    assert (await c.get(d + "/versions/1/file")).status_code == 404
    assert (await c.post(b + "/search", json={"query": query["query"]})).status_code == 409


async def test_grants_denies_revocation_and_cross_tenant(workspace):
    c, b, actor, store = workspace
    d = await upload(c, b, store)
    await publish(c, d)
    await publish(c, await upload(c, b, store, "隐藏报价由客户确认"))
    doc_id = d.split("/")[-1]
    actor[0] = "reader"
    assert not (await c.get(ROOT)).json()["items"]
    assert (await c.get(b)).status_code == 404
    actor[0] = "owner"
    dept = {"name": "项目部", "members": ["reader"]}
    assert (await c.put(b + "/departments", json=dept | {"members": ["other"]})).status_code == 422
    team = (await c.put(b + "/departments", json=dept)).json()["id"]
    allow = dict(kind="department", subject=team, document_id=doc_id, effect="allow")
    deny = dict(kind="user", subject="reader", document_id=None, effect="deny")
    policy = dict(revision=1, rules=[allow, deny])
    assert (await c.put(b + "/access", json=policy)).status_code == 200
    assert (await c.put(b + "/access", json=policy)).status_code == 409
    actor[0] = "reader"
    assert (await c.get(b)).status_code == 404
    actor[0] = "owner"
    assert (await c.put(b + "/access", json=dict(revision=2, rules=[allow]))).status_code == 200
    actor[0] = "reader"
    assert (await c.get(b)).json()["count"] == 1
    for path in (b + "/access", b + "/evaluations", d + "/versions/1/file", d + "/versions/1/chunks"):
        assert (await c.get(path)).status_code == 404
    found = await c.post(b + "/search", json={"query": "报价"})
    assert found.status_code == 200 and "隐藏" not in found.text
    assert (await c.delete(d)).status_code == 404
    actor[0] = "other"
    assert (await c.get(b)).status_code == 404
    actor[0] = "owner"
    assert (await c.put(b + "/departments", json=dept | {"id": team, "members": []})).status_code == 200
    actor[0] = "reader"
    assert (await c.post(b + "/search", json={"query": "报价"})).status_code == 404


async def test_corrupt_file_and_expired_lease(workspace):
    c, b, _, store = workspace
    assert (await c.post(b + "/documents", files={"file": ("bad.html", b"bad")})).status_code == 415
    response = await c.post(b + "/documents", files={"file": ("报价.txt", b"example")})
    assert response.status_code == 202
    first = await jobs.claim()
    async with jobs.SessionLocal.begin() as db:
        item = await db.get(Revision, first.id)
        item.expires = item.expires - jobs.LEASE * 2
    second = await jobs.claim()
    assert second.lease != first.lease
    with pytest.raises(RuntimeError):
        await jobs.persist(first, status="draft")
    store.put_bytes(second.object_key, b"changed", "text/plain")
    await jobs.index(second, store)
    v = (await c.get(b)).json()["documents"][0]["versions"][0]
    assert v["status"] == "failed" and "摘要" in v["error"]
    assert v["steps"][-1]["status"] == "failed"


async def test_image_generation_and_file_archive_permissions(workspace, monkeypatch):
    c, b, _, store = workspace
    assert (await c.put(b + "/attributes", json=dict(revision=1, classification=1,
        allowed_departments=[], allow_external=True))).status_code == 200
    monkeypatch.setattr(multimodal, "recognize", lambda data, mime, **kw: ("合同金额 500 元", "测试 OCR"))
    monkeypatch.setenv("KB_GENERATION_ENABLED", "1")
    monkeypatch.setenv("KB_ANSWER_MODEL", "test")
    monkeypatch.setenv("KB_VISION_ENABLED", "1")
    monkeypatch.setenv("KB_ANSWER_VISION", "1")
    monkeypatch.setenv("KB_VISION_MODEL", "test")
    seen = []
    def synthesize(query, hits, images):
        seen.append((hits, images))
        return "金额 500 元 [1]"
    monkeypatch.setattr(multimodal, "synthesize", synthesize)
    png = b"\x89PNG\r\n\x1a\n" + b"test"
    response = await c.post(b + "/documents", files={"file": ("合同.png", png, "image/png")})
    assert response.status_code == 202, response.text
    path = b + "/documents/" + response.json()["document_id"]
    await jobs.index(await jobs.claim(), store)
    await publish(c, path)
    result = await c.post(b + "/search", json={"query": "合同金额", "generate": True, "include_images": True})
    assert result.status_code == 200, result.text
    assert result.json()["answer"] == "金额 500 元 [1]"
    assert seen[0][1] == [(png, "image/png", 1)]
    async with jobs.SessionLocal.begin() as db:
        asset = await db.scalar(select(m.AssetFile).where(m.AssetFile.project_id.like("kb-%")))
        owner = await UserService(db).get_principal("owner")
        reader = await UserService(db).get_principal("reader")
        service = FileService(db, store)
        assert any(f.id == asset.id for f, _ in await service.list_files(owner))
        assert not await service.list_files(reader)
        with pytest.raises(FileServiceError):
            await service.get_detail(reader, asset.id)
        with pytest.raises(FileServiceError):
            await service.grant_access(owner, asset.id, "reader", "file:read")
        await service.update_status(owner, asset.id, "archived")
    assert (await c.post(b + "/search", json={"query": "合同金额"})).status_code == 409
    assert (await c.get(path + "/versions/1/file")).status_code == 409
    assert (await c.get(path + "/versions/1/chunks")).status_code == 409


async def test_generation_failure_keeps_evidence_and_denied_users_never_call_model(workspace, monkeypatch):
    c, b, actor, store = workspace
    assert (await c.put(b + "/attributes", json=dict(revision=1, classification=1,
        allowed_departments=[], allow_external=True))).status_code == 200
    path = await upload(c, b, store)
    await publish(c, path)
    monkeypatch.setenv("KB_GENERATION_ENABLED", "1")
    monkeypatch.setenv("KB_ANSWER_MODEL", "test")
    calls = []
    def unavailable(*args):
        calls.append(True)
        raise ValueError("模型不可用")
    monkeypatch.setattr(multimodal, "synthesize", unavailable)
    actor[0] = "reader"
    assert (await c.post(b + "/search", json={"query": "报价", "generate": True})).status_code == 404
    assert not calls
    actor[0] = "owner"
    result = await c.post(b + "/search", json={"query": "报价", "generate": True})
    assert result.status_code == 200
    assert result.json()["answer_mode"] == "extractive"
    assert result.json()["generation_warning"] and result.json()["hits"] and len(calls) == 1


async def test_knowledge_roles_delegation_and_attribute_boundaries(workspace):
    c, b, actor, store = workspace
    path = await upload(c, b, store)
    doc_id = path.split("/")[-1]
    rule = dict(kind="user", subject="reader", document_id=None, effect="allow",
                actions=["read", "publish", "evaluate"])
    assert (await c.put(b + "/access", json=dict(revision=1, rules=[rule]))).status_code == 200
    actor[0] = "reader"
    assert (await c.post(path + "/publish", json={"expected": 1, "version": 1})).status_code == 404
    async with jobs.SessionLocal.begin() as db:
        db.add_all([m.RolePermission(role_code="reader", permission_code=p)
                    for p in ("knowledge:publish", "knowledge:evaluate")])
        owner = await db.get(m.User, "owner")
        owner.knowledge_clearance = 3
    assert (await c.post(path + "/publish", json={"expected": 1, "version": 1})).status_code == 200
    assert (await c.post(b + "/search", json={"query": "报价", "expected_ids": [doc_id]})).status_code == 200
    assert (await c.post(path + "/rebuild", json=dict(expected=1, version=1, **SPLIT, reason=""))).status_code == 404
    assert (await c.put(b + "/access", json=dict(revision=2, rules=[]))).status_code == 404
    actor[0] = "owner"
    assert (await c.put(b + "/attributes", json=dict(revision=2, classification=2))).status_code == 200
    actor[0] = "reader"
    assert (await c.post(b + "/search", json={"query": "报价"})).status_code == 404
    actor[0] = "owner"
    deny = dict(kind="user", subject="reader", document_id=doc_id, effect="deny")
    assert (await c.put(b + "/access", json=dict(revision=3, rules=[rule, deny]))).status_code == 200
    assert (await c.put(b + "/attributes", json=dict(revision=4, classification=1))).status_code == 200
    actor[0] = "reader"
    assert (await c.post(path + "/publish", json={"expected": 1, "version": 1})).status_code == 404
    assert (await c.post(b + "/search", json={"query": "报价"})).status_code == 409


async def test_new_model_choices_and_external_policy(workspace):
    c, b, _, _ = workspace
    root = ROOT
    assert (await c.post(root, json={"name": "旧模型", "model": "local-ngram-512-v1"})).status_code == 422
    assert (await c.post(root, json={"name": "千问", "model": "text-embedding-v4"})).status_code == 422
    created = await c.post(root, json={"name": "千问", "model": "text-embedding-v4", "allow_external": True})
    assert created.status_code == 201
    assert (await c.post(b + "/search", json={"query": "报价", "generate": True})).status_code == 403


async def test_clearance_admin_is_tenant_scoped_and_cannot_change_self(workspace):
    from packages.services.iam_service import IamService, IamServiceError
    _, _, _, _ = workspace
    async with jobs.SessionLocal.begin() as db:
        owner = await UserService(db).get_principal("owner")
        reader = await UserService(db).get_principal("reader")
        service = IamService(db)
        for actor, target in ((owner, "owner"), (owner, "other"), (reader, "owner")):
            with pytest.raises(IamServiceError):
                await service.set_knowledge_clearance(actor, target, 3, "test")
        await service.set_knowledge_clearance(owner, "reader", 2, "test")
        assert (await UserService(db).get_principal("reader")).knowledge_clearance == 2
        assert await db.scalar(select(m.IamAuditLog).where(m.IamAuditLog.target_id == "reader"))


async def test_milvus_settings_and_published_search(workspace, monkeypatch):
    from packages.knowledge import milvus_store

    c, base, actor, objects = workspace
    monkeypatch.setenv("KB_MILVUS_URI", "http://milvus.test:19530")
    vectors = {}
    class FakeMilvus:
        def __init__(self, library, config):
            self.library = library
        def test(self):
            return True
        def upsert(self, tenant, revision, rows):
            assert tenant == "a"
            vectors[revision] = {milvus_store.passage_id(revision, r["index"]): .95 for r in rows}
        def search(self, tenant, revisions, vector, limit):
            assert tenant == "a"
            return {k: v for revision in revisions for k, v in vectors[revision].items()}
    real_store = milvus_store.MilvusStore
    monkeypatch.setattr(milvus_store, "MilvusStore", FakeMilvus)
    config = milvus_store.DEFAULT_CONFIG
    changed = await c.put(base + "/vector-store", json={
        "revision": 1, "vector_store": "milvus", "vector_config": config})
    assert changed.status_code == 200, changed.text
    assert (await c.post(base + "/vector-store/test")).json()["connected"]
    doc = await upload(c, base, objects)
    await publish(c, doc)
    found = await c.post(base + "/search", json={"query": "报价审批"})
    assert found.status_code == 200, found.text
    assert found.json()["hits"][0]["vector_score"] == .95
    assert any(s["name"] == "Milvus 向量召回" for s in found.json()["steps"])
    monkeypatch.setattr(milvus_store, "MilvusStore", real_store)
    monkeypatch.delenv("KB_MILVUS_URI")
    assert (await c.post(base + "/vector-store/test")).status_code == 503
    assert (await c.post(base + "/search", json={"query": "报价审批"})).status_code == 503
    keywords = await c.post(base + "/search", json={"query": "报价审批", "mode": "keyword"})
    assert keywords.status_code == 200 and keywords.json()["hits"]
    assert all("Milvus" not in step["name"] for step in keywords.json()["steps"])
    detail = (await c.get(base)).json()
    denied = await c.put(base + "/vector-store", json={
        "revision": detail["revision"], "vector_store": "postgres", "vector_config": config})
    assert denied.status_code == 409
    actor[0] = "other"
    assert (await c.post(base + "/search", json={"query": "报价审批"})).status_code == 404
