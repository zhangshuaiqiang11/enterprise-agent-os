"""Deterministically interleave ACL changes with real parsing and ranking.

These are PostgreSQL savepoint tests. Inject a single change at the thread boundary
to avoid timing-dependent sleeps and leave no committed tenant or file behind.
"""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from packages.data_sources.models import DataSource, DataSourceGrant
from packages.database.models import AssetFileGrant, Tenant, User
from packages.knowledge import service
from packages.knowledge.models import KnowledgeChunk
from packages.services.file_service import FileService
from packages.services.user_service import Principal
from packages.storage.object_store import MemoryObjectStore

pytestmark = [pytest.mark.integration, pytest.mark.security, pytest.mark.concurrency]


@pytest.fixture
async def indexed(db):
    tid, sid = uuid4().hex, uuid4().hex
    db.add(Tenant(id=tid, name="索引撤权验收"))
    await db.flush()

    def person():
        uid = uuid4().hex
        db.add(User(id=uid, username=uid, tenant_id=tid, password_hash="disabled"))
        return Principal(
            user_id=uid,
            username=uid,
            tenant_id=tid,
            roles=(),
            permissions=("agent:invoke", "file:read", "file:write"),
        )

    owner, reader = person(), person()
    await db.flush()
    db.add(
        DataSource(
            id=sid,
            tenant_id=tid,
            owner_id=reader.user_id,
            name="政策",
            kind="minio",
            connection_ref="assets",
            status="ready",
        )
    )
    await db.flush()
    db.add(DataSourceGrant(tenant_id=tid, source_id=sid, user_id=owner.user_id))
    store = MemoryObjectStore()
    files = FileService(db, store)
    file, _ = await files.upload(
        owner, "sales", "规定.md", "差旅报销限额为 697 元。".encode(), publish=True
    )
    await files.grant_access(owner, file.id, reader.user_id, "file:read")
    await db.commit()
    await service.index_file(db, owner, store, sid, file.id)
    return SimpleNamespace(source=sid, file=file.id, owner=owner, reader=reader, store=store)


def _interleave(monkeypatch, target, change):
    async def to_thread(func, *args, **kwargs):
        result = await asyncio.to_thread(func, *args, **kwargs)
        if func is target:
            await change()
        return result

    # Keep pytest's event loop and other async dependencies untouched.
    monkeypatch.setattr(service, "asyncio", SimpleNamespace(to_thread=to_thread))


async def test_source_revoked_during_embedding_preserves_prior_index(db, indexed, monkeypatch):
    async def revoke():
        await db.execute(
            delete(DataSourceGrant).where(
                DataSourceGrant.source_id == indexed.source,
                DataSourceGrant.user_id == indexed.owner.user_id,
            )
        )
        await db.commit()

    _interleave(monkeypatch, service._prepare, revoke)
    with pytest.raises(HTTPException) as error:
        await service.index_file(db, indexed.owner, indexed.store, indexed.source, indexed.file)
    assert error.value.status_code == 409
    parent, child = await db.scalars(
        select(KnowledgeChunk)
        .where(KnowledgeChunk.file_id == indexed.file)
        .order_by(KnowledgeChunk.position)
    )
    assert parent.element_type == "parent" and child.parent_chunk_id == parent.id
    for row in (parent, child):
        assert "697" in row.text and row.version == 1
        with pytest.raises(HTTPException) as denied:
            await service.evidence(db, indexed.owner, row.id)
        assert denied.value.status_code == 404


async def test_file_revoked_during_ranking_drops_citation_and_answer(db, indexed, monkeypatch):
    async def search():
        return await service.search(db, indexed.reader, "差旅报销", 3, None, indexed.source)

    before = await search()
    (citation,) = before["citations"]
    assert "697" in before["answer"]

    async def revoke():
        await db.execute(
            delete(AssetFileGrant).where(
                AssetFileGrant.file_id == indexed.file,
                AssetFileGrant.user_id == indexed.reader.user_id,
            )
        )
        await db.commit()

    _interleave(monkeypatch, service.retrieval.rank, revoke)
    after = await search()
    assert after["citations"] == [] and "697" not in after["answer"]
    with pytest.raises(HTTPException) as denied:
        await service.evidence(db, indexed.reader, citation["id"])
    assert denied.value.status_code == 404


async def test_new_publication_during_embedding_blocks_stale_write(db, indexed, monkeypatch):
    async def publish():
        files = FileService(db, indexed.store)
        await files.upload(
            indexed.owner,
            "sales",
            "规定.md",
            "差旅报销改为 809 元。".encode(),
            file_id=indexed.file,
            publish=True,
        )
        await db.commit()

    with monkeypatch.context() as patch:
        _interleave(patch, service._prepare, publish)
        with pytest.raises(HTTPException) as error:
            await service.index_file(db, indexed.owner, indexed.store, indexed.source, indexed.file)
        assert error.value.status_code == 409

    waiting = await service.search(db, indexed.reader, "差旅报销", 3, None, indexed.source)
    assert not waiting["citations"] and "697" not in waiting["answer"]
    await service.index_file(db, indexed.owner, indexed.store, indexed.source, indexed.file)
    new = await service.search(db, indexed.reader, "差旅报销", 3, None, indexed.source)
    assert "809" in new["answer"] and new["citations"][0]["version"] == 2


async def test_run_reviews_and_traces_follow_current_acl(db, indexed):
    user = indexed.reader
    case = await service.add_evaluation_case(
        db, user, round_no=1, query="差旅报销限额是多少？", expected_answer="697",
        expected_file_ids=[indexed.file], must_abstain=False,
    )
    baseline = await service.run_evaluation(db, user, 1)
    comparison = await service.run_evaluation(db, user, 4, 1, "agentic_no_graph")
    assert baseline["dataset_version"] == comparison["dataset_version"]
    assert baseline["report"]["corpus_version"] == comparison["report"]["corpus_version"]
    assert baseline["report"]["cases"][0]["route"] == "hybrid"
    assert comparison["report"]["cases"][0]["route"] == "table"
    assert comparison["report"]["abstention_recall"] is None
    tid = baseline["report"]["cases"][0]["trace_id"]
    assert not await service.list_traces(db, indexed.owner, trace_id=tid)
    with pytest.raises(HTTPException) as denied:
        await service.review_evaluation_case(db, indexed.owner, case["id"], "correct", "禁止", baseline["id"])
    assert denied.value.status_code == 404
    await service.review_evaluation_case(db, user, case["id"], "correct", "697", baseline["id"])
    notes = {r["id"]: r["report"]["cases"][0]["review_note"]
             for r in await service.list_evaluation_runs(db, user)}
    assert notes == {baseline["id"]: "697", comparison["id"]: None}
    await db.execute(delete(AssetFileGrant).where(AssetFileGrant.file_id == indexed.file))
    await db.commit()
    assert not await service.list_evaluation_cases(db, user, 1)
    assert all(not r["report"]["cases"][0]["review_note"] for r in await service.list_evaluation_runs(db, user))
    trace, = await service.list_traces(db, user, trace_id=tid)
    assert not trace["citations"] and "697" not in trace["answer"]
    with pytest.raises(HTTPException) as denied:
        await service.review_evaluation_case(db, user, case["id"], "correct", "697", baseline["id"])
    assert denied.value.status_code == 404


async def test_graph_failure_keeps_local_evidence_and_reports_cost(db, indexed, monkeypatch):
    def fail(*args, **kwargs):
        raise TimeoutError("private internal message")

    monkeypatch.setattr(service.graph, "configured", lambda: True)
    monkeypatch.setattr(service.graph, "retrieve_ids", fail)
    response = await service.search(db, indexed.reader, "差旅报销流程", 3, None, None)
    assert response["metrics"]["graph_calls"] == 1
    assert response["metrics"]["graph_status"] == "failed:TimeoutError"
    assert "697" in response["answer"] and "private" not in str(response)
    missing = await service.search(db, indexed.reader, "差旅报销的票据编号是多少？", 3, None, None)
    assert missing["metrics"]["stop_reason"] == "missing_field"
    assert not missing["citations"] and "697" not in missing["answer"]
