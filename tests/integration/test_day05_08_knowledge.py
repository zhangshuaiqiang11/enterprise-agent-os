"""Real PostgreSQL with rollback. No files or credentials leave the test process."""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from apps.admin_api.routers.knowledge import router
from packages.data_sources.models import DataSource, DataSourceGrant
from packages.database.models import AssetFileGrant, Tenant, User
from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services.file_service import FileService
from packages.services.user_service import Principal
from packages.storage.object_store import MemoryObjectStore, get_object_store

pytestmark = [pytest.mark.integration, pytest.mark.security]


async def test_citations_and_live_access(db):
    tid, sid = uuid4().hex, uuid4().hex
    db.add(Tenant(id=tid, name="知识库验收"))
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
            owner_id=owner.user_id,
            name="资料库",
            kind="minio",
            connection_ref="assets",
            status="ready",
        )
    )
    await db.flush()
    store = MemoryObjectStore()
    files = FileService(db, store)
    text = "外景拍摄差旅报销须在七天内提交车票。"
    file, version = await files.upload(owner, "media", "规则.md", text.encode(), publish=True)
    await db.commit()
    user = owner
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides.update(
        {get_db: lambda: db, get_current_user: lambda: user, get_object_store: lambda: store}
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test/api/v1/knowledge/"
    ) as client:

        async def index():
            return await client.post("index", json={"source_id": sid, "file_id": file.id})

        async def search(**kwargs):
            return await client.post("search", json={"query": "差旅报销", **kwargs})

        assert (await index()).json()["chunks"] == 2
        assert (await index()).json()["chunks"] == 2
        result = (await search()).json()
        (citation,) = result["citations"]
        assert "[1]" in result["answer"] and "七天" in result["answer"]
        assert result["route"] == "hybrid" and result["trace_id"]
        assert result["metrics"]["total_ms"] >= result["metrics"]["retrieval_ms"]
        assert "embedding" not in citation and "object_key" not in citation
        assert citation["sha256"] == version.sha256 and citation["version"] == 1
        assert text[citation["start"] : citation["end"]] == citation["text"]
        trace_items = (await client.get("traces")).json()["items"]
        assert trace_items[0]["id"] == result["trace_id"]
        assert trace_items[0]["citations"][0]["text"] == text
        exact_file = (await search(query="规则.md")).json()
        assert "找到当前可访问且已索引的文件" in exact_file["answer"]
        assert [item["file_id"] for item in exact_file["citations"]] == [file.id]
        created = await client.post(
            "evaluation/cases",
            json={
                "round_no": 1,
                "query": "外景拍摄差旅报销期限是多久？",
                "expected_answer": "七天",
                "expected_file_ids": [file.id],
                "must_abstain": False,
            },
        )
        assert created.status_code == 201
        unknown = await client.post(
            "evaluation/cases",
            json={"round_no": 1, "query": "银河系黑洞距离是多少？", "must_abstain": True},
        )
        assert unknown.status_code == 201
        case_id = created.json()["id"]
        assert (
            await client.patch(
                f"evaluation/cases/{case_id}/review",
                json={"label": "correct", "note": "引用了正确的原文期限"},
            )
        ).status_code == 200
        report = (await client.post("evaluation/run", json={"round_no": 1})).json()
        assert report["case_count"] == 2
        assert report["report"]["retrieval_recall_at_5"] == 1.0
        assert report["report"]["abstention_accuracy"] == 1.0
        assert (await client.get("evaluation/runs")).json()["items"][0]["id"] == report["id"]
        url = "evidence/" + citation["id"]
        assert (await client.get(url)).json()["text"] == text
        assert not (await search(project_id="other")).json()["citations"]
        assert not (await search(query="银河系黑洞")).json()["citations"]
        user = owner.model_copy(update={"tenant_id": uuid4().hex, "roles": ("admin",)})
        assert not (await search()).json()["citations"]
        assert not (await search(query="规则.md")).json()["citations"]
        assert (await client.get(url)).status_code == 404
        user = owner.model_copy(update={"permissions": ("file:read",)})
        assert (await search()).status_code == 403
        user = reader
        db.add(DataSourceGrant(tenant_id=tid, source_id=sid, user_id=user.user_id))
        await db.commit()
        assert not (await search()).json()["citations"]
        assert (await client.get(url)).status_code == 404
        await files.grant_access(owner, file.id, reader.user_id, "file:read")
        await db.commit()
        assert (await index()).status_code == 403
        assert (await search()).json()["citations"]
        await db.execute(delete(DataSourceGrant).where(DataSourceGrant.source_id == sid))
        await db.commit()
        assert not (await search()).json()["citations"]
        assert (await client.get(url)).status_code == 404
        db.add(DataSourceGrant(tenant_id=tid, source_id=sid, user_id=user.user_id))
        await db.execute(
            delete(AssetFileGrant).where(
                AssetFileGrant.file_id == file.id, AssetFileGrant.user_id == user.user_id
            )
        )
        await db.commit()
        assert not (await search()).json()["citations"]
        user = owner
        original = store.read_bytes(version.object_key)
        store.put_bytes(version.object_key, b"tampered", "text/plain")
        assert (await index()).status_code == 409
        store.put_bytes(version.object_key, original, "text/plain")
        assert (await search()).json()["citations"]
        await files.upload(
            owner, "media", "规则.md", "差旅报销改为五天。".encode(), file_id=file.id, publish=True
        )
        await db.commit()
        assert not (await search()).json()["citations"]
        assert (await client.get(url)).status_code == 404
        assert (await index()).json()["version"] == 2
        assert "五天" in (await search()).json()["answer"]
        cases = (await client.get("evaluation/cases?round_no=1")).json()["items"]
        assert [case["id"] for case in cases] == [unknown.json()["id"]]
        previous = (await client.get(f"traces/{result['trace_id']}")).json()
        assert not previous["citations"] and "七天" not in previous["answer"]
        await files.update_status(owner, file.id, "archived")
        await db.commit()
        assert not (await search()).json()["citations"]
        assert (await index()).status_code == 404
