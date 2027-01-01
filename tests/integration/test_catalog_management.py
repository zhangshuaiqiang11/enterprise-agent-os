"""Management API checks in a transaction-only PostgreSQL schema.

Each test creates its own schema inside a transaction and rolls it back. No
existing tenant, agent, or audit record is modified.
"""

from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from packages.database.models import (
    Agent,
    IamAuditLog,
    ManagedAgent,
    NavigationPreference,
    ReviewTask,
    Tenant,
    TenantAgent,
    User, Role, UserRole,
)
from packages.governance.asset_models import AgentAsset, AgentRelease, AgentReceipt
from packages.governance.platform_models import CapabilityRegistration, CustomSkill, PlatformEvidence
from packages.knowledge.library_models import Department, Library
from packages.database.session import Base, build_database_url, get_db
from packages.security.auth import get_current_user
from packages.services.user_service import Principal

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
async def catalog_db():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    schema = "catalog_test_" + uuid4().hex
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
                connection = await connection.execution_options(schema_translate_map={"iam": schema})
                tables = [
                    Tenant.__table__,
                    Agent.__table__,
                    TenantAgent.__table__,
                    ManagedAgent.__table__,
                    NavigationPreference.__table__,
                    IamAuditLog.__table__,
                    ReviewTask.__table__,
                    User.__table__, Role.__table__, UserRole.__table__,
                    Department.__table__, Library.__table__,
                    AgentAsset.__table__, AgentRelease.__table__, AgentReceipt.__table__,
                    CapabilityRegistration.__table__, CustomSkill.__table__, PlatformEvidence.__table__,
                ]
                await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
                async with AsyncSession(
                    bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
                ) as db:
                    db.add_all([
                        Tenant(id="test-a", name="A"),
                        Tenant(id="test-b", name="B"),
                        Agent(id="secure-review", name="审批", description="审批模板",
                              protocol="aegra", capability="review", binding="aegra-secure-review",
                              version="1", enabled=True),
                        Agent(id="patent-planner", name="专利", description="专利模板",
                              protocol="http", capability="patent", binding="http-patent-planner",
                              version="1", enabled=True),
                    ])
                    await db.flush()
                    db.add_all([
                        TenantAgent(tenant_id="test-a", agent_id="secure-review", enabled=True),
                        TenantAgent(tenant_id="test-b", agent_id="secure-review", enabled=True),
                        TenantAgent(tenant_id="test-a", agent_id="patent-planner", enabled=True),
                    ])
                    await db.commit()
                    yield db
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


def principal(tenant="test-a", *, admin=True):
    return Principal(
        user_id="test-user-" + tenant,
        username="tester",
        tenant_id=tenant,
        roles=("iam_admin",) if admin else (),
        permissions=("iam:manage", "agent:invoke", "review:read", "review:approve")
        if admin else ("agent:invoke",),
    )


@asynccontextmanager
async def management_client(db, user):
    from apps.admin_api.routers.catalog_management import router

    app = FastAPI()
    app.include_router(router)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "catalog-test"
        return await call_next(request)

    async def db_override():
        yield db

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[get_current_user] = lambda: user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


async def test_agent_management_requires_admin(catalog_db):
    async with management_client(catalog_db, principal(admin=False)) as client:
        for method, path, body in [
            ("GET", "/agents", None),
            ("GET", "/agents/templates", None),
            ("POST", "/agents", {"name": "测试", "description": "测试", "template_id": "secure-review"}),
            ("PATCH", "/agents/managed-" + "0" * 32, {"name": "测试"}),
            ("DELETE", "/agents/managed-" + "0" * 32, None),
        ]:
            response = await client.request(method, "/api/v1/management" + path, json=body)
            assert response.status_code == 403, (method, path, response.text)


async def test_managed_agent_lifecycle_is_tenant_scoped(catalog_db):
    async with management_client(catalog_db, principal()) as owner:
        response = await owner.post("/api/v1/management/agents", json={
            "name": "我的专利助手", "description": "测试说明", "template_id": "patent-planner",
        })
        assert response.status_code in (200, 201), response.text
        agent_id = response.json()["id"]
        assert response.json()["template_id"] == "patent-planner"

        async with management_client(catalog_db, principal("test-b")) as other:
            listing = await other.get("/api/v1/management/agents")
            assert listing.status_code == 200
            assert agent_id not in {item["id"] for item in listing.json()["items"]}
            assert (await other.patch(f"/api/v1/management/agents/{agent_id}",
                                      json={"name": "越权修改"})).status_code == 404
            assert (await other.delete(f"/api/v1/management/agents/{agent_id}")).status_code == 404

        response = await owner.patch(f"/api/v1/management/agents/{agent_id}",
                                     json={"name": "更新后的助手", "enabled": False})
        assert response.status_code == 200, response.text
        assert response.json()["name"] == "更新后的助手"
        assert response.json()["enabled"] is False
        response = await owner.patch(f"/api/v1/management/agents/{agent_id}", json={"enabled": True})
        assert response.status_code == 200, response.text
        response = await owner.delete(f"/api/v1/management/agents/{agent_id}")
        assert response.status_code in (200, 204), response.text

    link = await catalog_db.get(TenantAgent, ("test-a", agent_id))
    assert link is not None and link.enabled is False
    assert await catalog_db.get(Agent, agent_id) is not None
    assert (await catalog_db.get(TenantAgent, ("test-b", "secure-review"))).enabled
    audits = (await catalog_db.scalars(select(IamAuditLog).where(
        IamAuditLog.target_id == agent_id
    ))).all()
    assert {audit.action for audit in audits} >= {"agent.create", "agent.update"}
    assert all(audit.tenant_id == "test-a" for audit in audits)


async def test_templates_and_shared_records_cannot_be_managed_by_other_tenants(catalog_db):
    async with management_client(catalog_db, principal("test-b")) as client:
        response = await client.post("/api/v1/management/agents", json={
            "name": "越权助手", "description": "测试", "template_id": "patent-planner",
        })
        assert response.status_code == 403, response.text
        response = await client.patch("/api/v1/management/agents/secure-review", json={"name": "修改共享模板"})
        assert response.status_code in (403, 404, 409), response.text
        response = await client.delete("/api/v1/management/agents/secure-review")
        assert response.status_code in (403, 404, 409), response.text
    assert (await catalog_db.get(Agent, "secure-review")).name == "审批"
    assert (await catalog_db.get(TenantAgent, ("test-a", "secure-review"))).enabled


async def test_managed_review_checks_permissions_and_resource_tenant(catalog_db, monkeypatch):
    from packages.adapters.base import InvokeRequest
    from packages.services.agent_service import AgentService
    from fastapi import HTTPException

    @asynccontextmanager
    async def session_override():
        yield catalog_db

    monkeypatch.setattr("packages.services.agent_service.SessionLocal", session_override)
    catalog_db.add_all([
        ReviewTask(id="review-a", tenant_id="test-a", title="A 审批"),
        ReviewTask(id="review-b", tenant_id="test-b", title="B 审批"),
    ])
    await catalog_db.flush()
    async with management_client(catalog_db, principal()) as owner:
        response = await owner.post("/api/v1/management/agents", json={
            "name": "审批助手", "description": "测试", "template_id": "secure-review",
        })
        assert response.status_code in (200, 201), response.text
        agent_id = response.json()["id"]

    async def invoke(user, data):
        return await AgentService().invoke(
            client=None, registry=None, user=user, agent_id=agent_id,
            request=InvokeRequest(input=data), request_id="catalog-test",
        )

    limited = principal().model_copy(update={"permissions": ("agent:invoke", "review:read")})
    for user, payload, expected in [
        (limited, {"review_id": "review-a"}, 403),
        (principal(), {}, 422),
        (principal(), {"review_id": "review-b"}, 404),
        (principal("test-b"), {"review_id": "review-b"}, 404),
    ]:
        with pytest.raises(HTTPException) as exc:
            await invoke(user, payload)
        assert exc.value.status_code == expected

    async with management_client(catalog_db, principal()) as owner:
        response = await owner.delete(f"/api/v1/management/agents/{agent_id}")
        assert response.status_code in (200, 204)
    with pytest.raises(HTTPException) as exc:
        await invoke(principal(), {"review_id": "review-a"})
    assert exc.value.status_code == 404


async def test_revoking_template_hides_managed_alias_immediately(catalog_db):
    from packages.repositories.agent_repository import AgentRepository
    from packages.services.catalog_management import CatalogManagement

    manager = CatalogManagement(catalog_db, principal(), "catalog-test")
    alias = await manager.create("审批助手", "测试", "secure-review")
    agent_id = alias["id"]
    repository = AgentRepository(catalog_db)
    assert [a.id for a in await repository.list_enabled("test-a", agent_id=agent_id)] == [agent_id]

    link = await catalog_db.get(TenantAgent, ("test-a", "secure-review"))
    link.enabled = False
    await catalog_db.flush()
    assert await repository.list_enabled("test-a", agent_id=agent_id) == []
    assert [a.id for a in await repository.list_enabled("test-b", agent_id="secure-review")] == ["secure-review"]
    with pytest.raises(Exception) as exc:
        await manager.update(agent_id, {"enabled": True})
    assert getattr(exc.value, "status_code", None) == 409


async def test_navigation_is_tenant_scoped_and_keeps_management_reachable(catalog_db):
    async with management_client(catalog_db, principal()) as owner:
        response = await owner.get("/api/v1/management/navigation")
        assert response.status_code == 200
        original = response.json()["items"]
        by_id = {item["id"]: item for item in original}
        assert {n["id"] for n in original if n["parent_id"] == "catalog"} == {"agents", "mcp", "skills"}
        assert all(by_id[key]["parent_id"] is None for key in ("users", "roles", "permissions", "menus", "audits"))
        extra = [
            dict(id="custom-one", parent_id=None, label="业务目录", path=None, enabled=True),
            dict(id="custom-two", parent_id="custom-one", label="二级", path=None, enabled=True),
            dict(id="custom-three", parent_id="custom-two", label="三级", path="/studio", enabled=True),
        ]
        changes = original + extra
        response = await owner.put("/api/v1/management/navigation", json={"items": changes})
        assert response.status_code == 200, response.text
        assert (await owner.get("/api/v1/management/navigation")).json()["items"] == changes
        for invalid in (
            [dict(n, enabled=False) if n["id"] == "menus" else n for n in changes],
            [dict(n, parent_id="custom-three") if n["id"] == "custom-one" else n for n in changes],
            [dict(n, parent_id="custom-two") if n["id"] == "studio" else n for n in changes] +
                [dict(id="custom-four", parent_id="custom-three", label="四级", path=None, enabled=True)],
            [dict(n, path="https://example.com") if n["id"] == "custom-three" else n for n in changes],
            [dict(n, parent_id="missing") if n["id"] == "custom-three" else n for n in changes],
        ):
            assert (await owner.put("/api/v1/management/navigation", json={"items": invalid})).status_code == 422

    async with management_client(catalog_db, principal("test-b")) as other:
        assert (await other.get("/api/v1/management/navigation")).json()["items"] == original
    async with management_client(catalog_db, principal(admin=False)) as normal:
        assert (await normal.put("/api/v1/management/navigation", json={"items": changes})).status_code == 403


async def test_legacy_navigation_is_upgraded_on_read(catalog_db):
    from packages.database.models import NavigationPreference
    catalog_db.add(NavigationPreference(tenant_id="test-a", settings=[
        {"key": "skills", "enabled": False}, {"key": "agents", "enabled": True},
        {"key": "mcp", "enabled": True}, {"key": "users", "enabled": True},
    ]))
    await catalog_db.flush()
    async with management_client(catalog_db, principal()) as client:
        data = (await client.get("/api/v1/management/navigation")).json()["items"]
    children = [n for n in data if n["parent_id"] == "catalog"]
    assert [n["id"] for n in children] == ["skills", "agents", "mcp"]
    assert children[0]["enabled"] is False
    assert next(n for n in data if n["id"] == "users")["parent_id"] is None


async def test_skill_catalog_uses_current_principal_permissions(catalog_db):
    user = principal("shenzhen").model_copy(update={"permissions": (
        "iam:manage", "agent:invoke", "quote:read",
    )})
    async with management_client(catalog_db, user) as client:
        response = await client.get("/api/v1/management/skills")
        assert response.status_code == 200
        skills = response.json()["items"]
        assert {skill["name"] for skill in skills} == {"quote-brief"}
        assert skills[0]["available"] and len(skills[0]["trusted_sha256"]) == 64
    async with management_client(catalog_db, principal(admin=False)) as normal:
        assert (await normal.get("/api/v1/management/skills")).status_code == 403


async def test_composed_asset_release_acl_and_regression_gate(catalog_db, monkeypatch):
    from apps.admin_api.routers import catalog_management as router
    from packages.governance import asset_runtime, assets
    from fastapi import HTTPException

    user = principal()
    async def runner(actor, text, nodes, *args):
        return ({"status":"completed","elapsed_ms":2.4,"nodes":[
            {"id":n.id,"capability":n.capability,"dependencies":[],"status":"completed","elapsed_ms":1.0}
            for n in nodes]}, [], "review-001 已查到")
    async def current(actor):
        return actor
    monkeypatch.setattr(router, "run_nodes", runner)
    monkeypatch.setattr(asset_runtime, "fresh", current)
    definition = {"name":"审批助手","tools":["get_case_review"]}
    async with management_client(catalog_db, user) as client:
        path = "/api/v1/management/compositions"
        response = await client.post(path,json={"definition":definition})
        assert response.status_code==201, response.text
        detail=response.json()
        aid=detail["id"]
        path+="/"+aid
        async def action(action,version=1,expected=None,percent=0):
            return await client.post(path+"/release",json={"action":action,"version":version,
                "expected":detail["revision"] if expected is None else expected,"percent":percent})
        async def check(version=1,expected_text=None):
            return await client.post(path+"/test",json={"expected":detail["revision"],
                "version":version,"text":"查询 review-001","expected_text":expected_text or []})
        assert (await action("publish")).status_code==409
        response=await check(expected_text=["NOT FOUND"])
        assert response.status_code==200, response.text
        assert response.json()["passed"] is False
        detail=response.json()["detail"]
        assert (await action("publish")).status_code==409
        response=await check(expected_text=["review-001"])
        assert response.status_code==200, response.text
        detail=response.json()["detail"]
        assert response.json()["passed"] is True
        assert (await action("publish",expected=1)).status_code==409
        monkeypatch.setenv("AGENT_REQUIRE_ARENA_GATE", "true")
        assert (await action("publish")).status_code==409
        # Exercise the remaining lifecycle in explicit development mode.
        monkeypatch.setenv("AGENT_REQUIRE_ARENA_GATE", "false")
        response=await action("publish")
        assert response.status_code==200, response.text
        detail=response.json()
        assert detail["active"]==1
        assert (await assets.authorized_release(catalog_db,user,aid))[1].version==1
        for other in (principal("test-b"), Principal(user_id="uninvited", username="other",
                        tenant_id=user.tenant_id,roles=(),permissions=("agent:invoke","review:read"))):
            with pytest.raises(HTTPException) as denied:
                await assets.authorized_release(catalog_db,other,aid)
            assert denied.value.status_code==404
        async with management_client(catalog_db,principal("test-b")) as other:
            assert (await other.get(path)).status_code==404
        response=await client.put(path,json={"expected":detail["revision"],"definition":definition|{"name":"审批助手 v2"}})
        assert response.status_code==200, response.text
        detail=response.json()
        response=await check(version=2,expected_text=["review-001"])
        assert response.status_code==200, response.text
        detail=response.json()["detail"]
        response=await action("canary",2,percent=20)
        assert response.status_code==200, response.text
        detail=response.json()
        assert detail["active"]==1 and detail["candidate"]=="2"
        response=await action("publish",2)
        assert response.status_code==200, response.text
        detail=response.json()
        response=await action("rollback",1)
        assert response.status_code==200, response.text
        detail=response.json()
        assert detail["active"]==1 and detail["candidate"] is None
        response=await action("disable")
        assert response.status_code==200, response.text
        with pytest.raises(HTTPException):
            await assets.authorized_release(catalog_db,user,aid)
