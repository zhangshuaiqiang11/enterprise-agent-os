"""End-to-end SQL lab on an ephemeral PostgreSQL 17, isolated from user data."""
from importlib import import_module
import os
import secrets
import subprocess
import time

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import psycopg
from psycopg import sql
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apps.admin_api.routers.data_sources import router
from packages.data_sources import query_service as svc
from packages.database.session import Base, build_database_url, get_db
from packages.security.auth import create_access_token
from packages.services.user_service import UserService

pytestmark = [pytest.mark.integration, pytest.mark.security]
BASE = "/api/v1/data-sources"


@pytest.fixture(scope="module")
def pg():
    # Only the new process uses these random credentials. No host volumes.
    env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_hex(24))
    container = subprocess.check_output([
        "docker", "run", "--pull=never", "-d", "--rm", "--tmpfs", "/var/lib/postgresql/data",
        "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD", "postgres:17",
    ], env=env, text=True).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip().split(":")[-1]
        admin = build_database_url().set(host="127.0.0.1", port=int(port), database="postgres",
                                         username="postgres", password=env["POSTGRES_PASSWORD"])
        url = admin.set(username="lab_app", password=secrets.token_hex(24))
        for attempt in range(60):
            try:
                with psycopg.connect(**admin.translate_connect_args(database="dbname", username="user"), connect_timeout=2) as c:
                    c.execute("CREATE SCHEMA iam")
                    c.execute(sql.SQL("CREATE ROLE lab_app LOGIN PASSWORD {}").format(sql.Literal(url.password)))
                break
            except psycopg.OperationalError:
                if attempt == 59:
                    raise
                time.sleep(0.25)
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("PLATFORM_DB_USER", url.username)
            engine = create_engine(admin, hide_parameters=True)
            with engine.begin() as c:
                tables = """tenants users roles permissions user_roles role_permissions tenant_role_permission_overrides quotes quote_grants
                            asset_files data_sources data_source_grants data_source_events""".split()
                Base.metadata.create_all(c, tables=[Base.metadata.tables["iam." + name] for name in tables])
                c.execute(text("GRANT USAGE ON SCHEMA iam TO lab_app"))
                c.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA iam TO lab_app"))
                c.execute(text("GRANT INSERT, UPDATE ON iam.data_sources, iam.data_source_events TO lab_app"))
                c.execute(text("GRANT INSERT, DELETE ON iam.data_source_grants TO lab_app"))
                migration = import_module("migrations.versions.d05090000001_query_reader")
                with Operations.context(MigrationContext.configure(c)):
                    migration.upgrade()
                    migration.downgrade()
                    migration.upgrade()
                seed(c)
            yield engine, url
            engine.dispose()
    finally:
        subprocess.run(["docker", "stop", "-t", "2", container], check=True, capture_output=True)


def seed(c):
    for stmt in (
        "INSERT INTO iam.tenants VALUES ('A','甲'),('B','乙')",
        """INSERT INTO iam.users (id,username,tenant_id,password_hash) VALUES
           ('alice','alice','A','disabled'),('bob','bob','A','disabled'),
           ('eve','eve','B','disabled'),('manager','manager','A','disabled')""",
        "INSERT INTO iam.roles VALUES ('analyst','分析'),('admin','管理')",
        """INSERT INTO iam.permissions VALUES ('quote:read','报价'),('agent:invoke','调用'),
            ('file:read','文件'),('data:manage','管理')""",
        """INSERT INTO iam.role_permissions VALUES ('analyst','quote:read'),('analyst','agent:invoke'),
            ('analyst','file:read'),('admin','data:manage'),('admin','agent:invoke')""",
        """INSERT INTO iam.user_roles VALUES ('alice','analyst'),('alice','admin'),
           ('bob','analyst'),('eve','analyst'),('manager','admin')""",
        """INSERT INTO iam.quotes VALUES ('q1','A','摄影',100000,123,'published'),
           ('q2','A','剪辑',150050,456,'published'),('q3','A','已归档',900000,111,'archived'),
           ('q4','B','跨租户',800000,111,'published'),('q5','A','无授权',700000,111,'published')""",
        """INSERT INTO iam.quote_grants VALUES ('q1','alice','quote:read'),('q2','alice','quote:read'),
           ('q3','alice','quote:read'),('q4','alice','quote:read'),('q1','bob','quote:read')""",
        """INSERT INTO iam.asset_files(id,tenant_id,owner_id,project_id,filename,media_kind,mime_type,status)
           VALUES ('f1','A','alice','p','1','image','image/png','published'),
           ('f2','A','alice','p','2','image','image/png','draft'),
           ('f3','A','bob','p','3','image','image/png','published')""",
    ):
        c.execute(text(stmt))


@pytest.fixture
async def lab(pg, monkeypatch):
    admin, url = pg
    writer = create_async_engine(url, hide_parameters=True)
    reader = create_async_engine(url, hide_parameters=True)
    monkeypatch.setattr(svc, "reader_engine", reader)
    monkeypatch.setattr("packages.data_sources.connectors.build_database_url", lambda db_url=url: db_url)
    app = FastAPI()
    app.include_router(router)

    async def sessions():
        async with AsyncSession(writer, expire_on_commit=False) as db:
            yield db

    app.dependency_overrides[get_db] = sessions
    headers = {}
    async with AsyncSession(writer) as db:
        for uid in ("alice", "bob", "eve", "manager"):
            actor = await UserService(db).get_principal(uid)
            headers[uid] = {"Authorization": "Bearer " + create_access_token(actor)}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://local") as client:
            owner = headers["alice"]
            sources = (await client.get(BASE, headers=owner)).json()["items"]
            if not sources:
                res = await client.post(BASE, headers=owner, json={
                    "name": "测试", "kind": "postgresql", "connection_ref": "platform"})
                assert res.status_code == 201
                url = BASE + "/" + res.json()["id"]
                for step in ("test", "discover"):
                    assert (await client.post(url + "/" + step, headers=owner)).status_code == 200
            else:
                url = BASE + "/" + sources[0]["id"]
            yield client, headers, url, admin
    finally:
        await reader.dispose()
        await writer.dispose()


async def test_api(lab):
    client, h, url, admin = lab
    query = url + "/ask-sql"

    async def ask(q, who="alice"):
        return await client.post(query, headers=h[who], json={"question": q})

    assert (await client.post(query, json={"question": "报价数量"})).status_code == 401
    for field in ("sql", "tenant_id", "user_id", "limit"):
        assert (await client.post(query, headers=h["alice"],
                                  json={"question": "报价数量", field: "x"})).status_code == 422
    assert (await ask("报价数量", "eve")).status_code == 404
    assert (await ask("报价数量", "bob")).status_code == 404
    for uid in ("bob", "manager"):
        assert (await client.put(url + "/grants/" + uid, headers=h["alice"])).status_code == 200
    assert (await ask("报价数量", "manager")).status_code == 403
    assert (await ask("报价数量", "bob")).json()["rows"] == [[1]]
    assert (await client.delete(url + "/grants/bob", headers=h["alice"])).status_code == 200
    assert (await ask("报价数量", "bob")).status_code == 404
    for question, expected in (
        ("我能查看的已发布报价有多少条", [[2]]), ("已发布报价总金额", [["2500.50"]]),
        ("已发布报价平均金额", [["1250.25"]]), ("超过1000元的报价有多少条", [[1]]),
        ("金额最高的前1条报价", [["剪辑", "1500.50"]]), ("我的文件按类型统计", [["image", 1]]),
        ("我的文件有多少个", [[1]]), ("超过9000元的报价总金额", [[None]]),
    ):
        response = await ask(question)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["rows"] == expected and "alice" not in result["sql"]
        assert result["truncated"] == ("前1条" in question)
        with admin.connect() as c:
            event = c.execute(text("SELECT outcome,metrics FROM iam.query_events WHERE id=:id"),
                              {"id": result["trace_id"]}).one()
            assert event.outcome == "ok" and question not in str(event.metrics)
            assert "剪辑" not in str(event.metrics) and "estimated_cost" in event.metrics
    for q in ("成本多少", "所有公司报价数量", "金额最高的前51条报价", "去年报价总金额"):
        assert (await ask(q)).status_code == 422
    with admin.connect() as c:
        codes = set(c.execute(text("SELECT outcome FROM iam.query_events")).scalars())
        assert {"ok", "source_denied", "business_denied", "unsupported", "row_budget"} <= codes


async def test_normal_chat_uses_the_authorized_database_service(lab, pg, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from apps.admin_api.routers import studio
    from packages.database import session
    from packages.governance import asset_runtime

    _, db_url = pg
    engine = create_async_engine(db_url, hide_parameters=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    monkeypatch.setattr(asset_runtime, "SessionLocal", sessions)
    try:
        async with sessions() as db:
            service = UserService(db)
            alice = await service.get_principal("alice")
            eve = await service.get_principal("eve")
        request = SimpleNamespace(state=SimpleNamespace(request_id="studio-db-test"))
        prompt = "只查数据库，统计我可见的报价总金额"
        for actor, expected in ((alice, True), (eve, False)):
            parsed = await studio.detect_chat_intent(prompt, [], actor)
            assert parsed["source_plan"]["sources"] == ["database"]
            answer, meta = await studio.reply_chat(parsed, [], actor, request)
            if expected:
                assert "2500.50" in answer and meta["live_result_only"] and meta["outcome"] == "completed"
            else:
                assert "2500.50" not in answer and meta["error_code"] == "DATABASE_SOURCE_UNAVAILABLE"
    finally:
        await engine.dispose()


async def test_reader_and_budget(lab, monkeypatch):
    client, h, url, admin = lab
    async with svc.reader_engine.begin() as c:
        await svc.set_reader(c)
        assert await c.scalar(text("SHOW transaction_read_only")) == "on"
        assert not await c.scalar(text("SELECT has_column_privilege('iam.quotes','cost_cents','SELECT')"))
        assert not await c.scalar(text("SELECT has_table_privilege('iam.asset_files','UPDATE')"))
    async with svc.reader_engine.begin() as c:
        assert await c.scalar(text("SELECT session_user=current_user"))
    with monkeypatch.context() as patch:
        patch.setattr(svc, "MAX_COST", 0)
        r = await client.post(url + "/ask-sql", headers=h["alice"], json={"question": "报价数量"})
        assert r.status_code == 422 and "预算" in r.text
    for table, expected in (("quotes", 504), ("query_events", 503)):
        with admin.begin() as c:
            c.execute(text(f"LOCK iam.{table} IN ACCESS EXCLUSIVE MODE"))
            r = await client.post(url + "/ask-sql", headers=h["alice"], json={"question": "报价数量"})
            assert r.status_code == expected and "rows" not in r.json(), r.text
    with admin.connect() as c:
        outcomes = set(c.execute(text("SELECT outcome FROM iam.query_events")).scalars())
        assert {"timeout", "cost_budget"} <= outcomes


async def test_privilege_drift_is_blocked(lab):
    """An accidental extra column grant should disable even a count-only query."""
    client, h, url, admin = lab
    with admin.begin() as c:
        oid = c.scalar(text("SELECT oid FROM pg_database WHERE datname=current_database()"))
        role = f"ea_query_{int(oid)}"
        c.execute(text(f"GRANT SELECT(cost_cents) ON iam.quotes TO {role}"))
    try:
        r = await client.post(url + "/ask-sql", headers=h["alice"], json={"question": "报价数量"})
        assert r.status_code == 503 and "角色权限异常" in r.text and "rows" not in r.json()
    finally:
        with admin.begin() as c:
            c.execute(text(f"REVOKE SELECT(cost_cents) ON iam.quotes FROM {role}"))


async def test_lost_permission_after_read(lab, monkeypatch):
    client, h, url, admin = lab
    original = svc.execute

    async def read_then_revoke(query, metrics):
        result = await original(query, metrics)
        with admin.begin() as c:
            c.execute(text("DELETE FROM iam.user_roles WHERE user_id='alice' AND role_code='analyst'"))
        return result

    monkeypatch.setattr(svc, "execute", read_then_revoke)
    try:
        r = await client.post(url + "/ask-sql", headers=h["alice"], json={"question": "报价数量"})
        assert r.status_code == 403 and "rows" not in r.json()
    finally:
        with admin.begin() as c:
            c.execute(text("INSERT INTO iam.user_roles VALUES ('alice','analyst') ON CONFLICT DO NOTHING"))
