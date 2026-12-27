"""Actual PostgreSQL, MinIO and SQLite. Run requests as the application role and roll back fixtures."""

import json
import os
import sqlite3
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apps.admin_api.routers.data_sources import router
from packages.data_sources.service import authorized_source_ids
from packages.database.models import Tenant, User, UserRole
from packages.database.session import build_database_url, get_db
from packages.security.auth import create_access_token
from packages.services.user_service import UserService

pytestmark = [pytest.mark.integration, pytest.mark.security]
BASE = "/api/v1/data-sources"


@pytest.fixture
async def api():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    try:
        async with engine.connect() as conn, conn.begin() as transaction:
            async with AsyncSession(
                bind=conn,
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ) as db:
                tenants = [uuid4().hex, uuid4().hex]
                db.add_all(Tenant(id=tid, name="数据源验证") for tid in tenants)
                await db.flush()
                users = [
                    User(
                        id=uuid4().hex,
                        username=uuid4().hex,
                        tenant_id=tid,
                        password_hash="disabled",
                    )
                    for tid in (*tenants, tenants[0])
                ]
                db.add_all(users)
                await db.flush()
                db.add_all(UserRole(user_id=u.id, role_code="iam_admin") for u in users[:2])
                await db.commit()
                role = engine.dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
                await conn.execute(text(f"SET LOCAL ROLE {role}"))
                principals = [await UserService(db).get_principal(u.id) for u in users]
                app = FastAPI()
                app.include_router(router)
                app.dependency_overrides[get_db] = lambda: db
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    yield client, db, principals
            await transaction.rollback()
    finally:
        await engine.dispose()


def auth(user):
    return {"Authorization": "Bearer " + create_access_token(user)}


@pytest.mark.parametrize(("kind", "alias"), [("postgresql", "platform"), ("minio", "assets")])
async def test_catalog_and_live_permissions(api, kind, alias):
    client, db, (owner, other, reader) = api
    body = {"kind": kind, "name": "业务源", "connection_ref": alias}
    assert (await client.get(BASE)).status_code == 401
    assert (await client.post(BASE, headers=auth(reader), json=body)).status_code == 403
    assert (await client.get(BASE + "/connectors", headers=auth(reader))).status_code == 403
    assert (await client.get(BASE + "/metrics", headers=auth(reader))).status_code == 403
    assert (await client.get(BASE + "/metrics")).status_code == 401
    assert (
        await client.post(BASE, headers=auth(owner), json={**body, "tenant_id": other.tenant_id})
    ).status_code == 422
    assert (
        await client.post(
            BASE, headers=auth(owner), json={**body, "connection_ref": "https://invalid"}
        )
    ).status_code == 422
    response = await client.post(BASE, headers=auth(owner), json=body)
    assert response.status_code == 201 and response.json()["status"] == "registered"
    sid = response.json()["id"]
    url = BASE + "/" + sid
    assert (await client.post(BASE, headers=auth(owner), json=body)).status_code == 409
    assert (await client.post(BASE, headers=auth(other), json=body)).status_code == 201
    assert (await client.post(url + "/test", headers=auth(other))).status_code == 404
    assert (await client.post(url + "/test", headers=auth(owner))).json()["status"] == "connected"
    assert not await authorized_source_ids(db, owner)
    response = await client.post(url + "/discover", headers=auth(owner))
    assert response.status_code == 200 and response.json()["status"] == "ready"
    assert all(table["columns"] for table in response.json()["schema"])
    tables = {table["name"] for table in response.json()["schema"]}
    if kind == "postgresql":
        assert "quotes" in tables and "users" not in tables and "password_hash" not in response.text
    else:
        assert tables == {"objects"} and "tenants/" not in response.text
    assert (await client.post(url + "/test", headers=auth(owner))).json()["status"] == "ready"
    metrics = (await client.get(BASE + "/metrics", headers=auth(owner))).json()
    assert metrics["total"] == 5
    assert metrics["actions"]["register"]["count"] == 2
    assert metrics["actions"]["register"]["failed"] == 1
    assert metrics["actions"]["test"]["count"] == 2
    assert metrics["actions"]["test"]["p50_ms"] >= 0
    assert metrics["actions"]["test"]["p95_ms"] >= metrics["actions"]["test"]["p50_ms"]
    assert metrics["actions"]["discover"]["latest_tables"] > 0
    assert metrics["actions"]["discover"]["latest_columns"] > 0
    other_metrics = (await client.get(BASE + "/metrics", headers=auth(other))).json()
    assert other_metrics["total"] == 1 and other_metrics["actions"]["register"]["count"] == 1
    assert other_metrics["actions"]["test"]["p50_ms"] is None
    assert other_metrics["actions"]["test"]["p95_ms"] is None
    assert other_metrics["actions"]["discover"]["latest_tables"] is None
    assert (await client.get(BASE + "/catalog", headers=auth(reader))).json()["items"] == []
    assert (
        await client.put(url + "/grants/" + other.user_id, headers=auth(owner))
    ).status_code == 404
    grant_url = url + "/grants/" + reader.user_id
    for _ in range(2):
        assert (await client.put(grant_url, headers=auth(owner))).status_code == 200
    assert await authorized_source_ids(db, reader, kind=kind) == {sid}
    assert not await authorized_source_ids(db, reader, kind="sqlite")
    assert not await authorized_source_ids(db, other)
    (item,) = (await client.get(BASE + "/catalog", headers=auth(reader))).json()["items"]
    assert (
        item["id"] == sid and not item["can_manage"] and item["schema"] == response.json()["schema"]
    )
    assert (await client.post(url + "/discover", headers=auth(reader))).status_code == 403
    for _ in range(2):
        assert (await client.delete(grant_url, headers=auth(owner))).status_code == 200
    assert (
        await client.delete(url + "/grants/" + owner.user_id, headers=auth(owner))
    ).status_code == 400
    actions = (await client.get(BASE + "/metrics", headers=auth(owner))).json()["actions"]
    for action in ("grant", "revoke"):
        assert actions[action]["count"] == 3 and actions[action]["failed"] == 1
    assert not await authorized_source_ids(db, reader)
    assert (await client.get(BASE + "/catalog", headers=auth(reader))).json()["items"] == []


async def test_sqlite_alias_is_tenant_scoped_and_connection_failure_invalidates_schema(
    api, tmp_path, monkeypatch
):
    client, db, (owner, other, _) = api
    path = tmp_path / "private-sales.sqlite"
    with sqlite3.connect(path) as sqlite:
        sqlite.execute("CREATE TABLE orders (number TEXT, amount INTEGER)")
        sqlite.execute("INSERT INTO orders VALUES ('never_return_this', 42)")
    sqlite.close()
    env = "DATA_SOURCE_DSN_SALES"
    monkeypatch.setenv(env, str(path))
    monkeypatch.setenv(
        "DATA_SOURCE_CONNECTORS",
        json.dumps({owner.tenant_id: {"sales": {"kind": "sqlite", "env": env}}}),
    )
    body = {"name": "销售", "kind": "sqlite", "connection_ref": "sales"}
    assert (await client.post(BASE, headers=auth(other), json=body)).status_code == 400
    other_actions = (await client.get(BASE + "/metrics", headers=auth(other))).json()["actions"]
    other_register = other_actions["register"]
    assert other_register["failed"] == 1 and other_register["latest_success_at"] is None
    assert "sales" not in (await client.get(BASE + "/connectors", headers=auth(other))).text
    response = await client.get(BASE + "/connectors", headers=auth(owner))
    assert "sales" in response.text and env not in response.text and str(path) not in response.text
    response = await client.post(BASE, headers=auth(owner), json=body)
    url = BASE + "/" + response.json()["id"]
    response = await client.post(url + "/discover", headers=auth(owner))
    assert response.json()["schema"] == [
        {
            "name": "orders",
            "columns": [
                {"name": "number", "type": "TEXT"},
                {"name": "amount", "type": "INTEGER"},
            ],
        }
    ]
    assert "never_return_this" not in response.text and str(path) not in response.text
    monkeypatch.delenv(env)
    assert not await authorized_source_ids(db, owner)
    assert (await client.get(BASE + "/catalog", headers=auth(owner))).json()["total"] == 0
    monkeypatch.setenv(env, str(tmp_path / "private-missing.sqlite"))
    failure = await client.post(url + "/test", headers=auth(owner))
    assert failure.status_code == 502 and "private-missing" not in failure.text
    assert not (tmp_path / "private-missing.sqlite").exists()
    assert not await authorized_source_ids(db, owner)
    (item,) = (await client.get(BASE, headers=auth(owner))).json()["items"]
    assert item["status"] == "failed" and item["schema"] == []
    assert (await client.post(url + "/discover", headers=auth(owner))).status_code == 502
    actions = (await client.get(BASE + "/metrics", headers=auth(owner))).json()["actions"]
    events = actions["test"]
    assert events["failed"] == 1 and events["p95_ms"] is not None
    discovery = actions["discover"]
    assert discovery["failed"] == 1 and discovery["count"] == 2
    assert discovery["latest_success_at"] < discovery["latest_at"]
    assert discovery["latest_tables"] == 1 and discovery["latest_columns"] == 2


async def test_metrics_bound_window_before_computing_nearest_rank_percentiles(api):
    client, db, (owner, other, _) = api
    assert not await db.scalar(
        text("SELECT has_table_privilege('iam.data_source_events', 'UPDATE,DELETE,TRUNCATE')")
    )
    # The oldest event is a failure. The retained 1,000 samples are exactly 1..1,000 ms.
    await db.execute(
        text("""
            INSERT INTO iam.data_source_events
                (id, tenant_id, source_id, actor_id, action, status, duration_ms, created_at)
            SELECT replace(gen_random_uuid()::text, '-', ''), :tenant, :source, :actor,
                   'test', CASE WHEN n = 0 THEN 'failed' ELSE 'success' END, n,
                   now() - (1000 - n) * interval '1 second'
            FROM generate_series(0, 1000) AS t(n)
        """),
        {"tenant": owner.tenant_id, "source": uuid4().hex, "actor": owner.user_id},
    )
    metrics = (await client.get(BASE + "/metrics", headers=auth(owner))).json()
    assert metrics["window"] == "latest_1000_events" and metrics["total"] == 1000
    probes = metrics["actions"]["test"]
    assert probes["count"] == 1000 and probes["failed"] == 0
    assert probes["p50_ms"] == 500 and probes["p95_ms"] == 950
    assert (await client.get(BASE + "/metrics", headers=auth(other))).json()["total"] == 0


@pytest.mark.fault
async def test_probe_timeout_is_counted_and_driver_message_is_never_persisted(api, monkeypatch):
    client, db, (owner, _, _) = api
    body = {"name": "故障模拟", "kind": "minio", "connection_ref": "assets"}
    response = await client.post(BASE, headers=auth(owner), json=body)
    url = BASE + "/" + response.json()["id"]

    def fail_probe(*args):
        raise TimeoutError("private_driver_detail")

    monkeypatch.setattr("packages.data_sources.service.probe", fail_probe)
    failure = await client.post(url + "/discover", headers=auth(owner))
    assert failure.status_code == 502 and "private_driver_detail" not in failure.text
    metrics = (await client.get(BASE + "/metrics", headers=auth(owner))).json()
    discovery = metrics["actions"]["discover"]
    assert discovery["count"] == discovery["failed"] == 1
    assert discovery["latest_tables"] is None and discovery["latest_columns"] is None
    code = await db.scalar(
        text("SELECT error_code FROM iam.data_source_events WHERE tenant_id=:tid AND action='discover'"),
        {"tid": owner.tenant_id},
    )
    assert code == "TimeoutError"
