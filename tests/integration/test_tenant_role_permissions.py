"""Tenant role overrides, tested in an isolated transaction-only PostgreSQL schema."""

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from packages.database.models import (
    IamAuditLog,
    Permission,
    Role,
    RolePermission,
    Tenant,
    TenantRolePermissionOverride,
    User,
    UserRole,
)
from packages.database.session import Base, build_database_url
from packages.services.iam_service import IamService, IamServiceError
from packages.services.user_service import UserService

pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
async def tenant_iam_db():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    schema = "iam_test_" + uuid4().hex
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
                connection = await connection.execution_options(schema_translate_map={"iam": schema})
                tables = [
                    Tenant.__table__, User.__table__, Role.__table__, Permission.__table__,
                    UserRole.__table__, RolePermission.__table__,
                    TenantRolePermissionOverride.__table__, IamAuditLog.__table__,
                ]
                await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
                async with AsyncSession(
                    bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
                ) as db:
                    db.add_all([Tenant(id="tenant-a", name="A"), Tenant(id="tenant-b", name="B")])
                    db.add_all([Role(code=code, name=code) for code in (
                        "iam_admin", "shared", "actor-extra", "privileged",
                    )])
                    db.add_all([Permission(code=code, name=code) for code in (
                        "iam:manage", "agent:invoke", "quote:read", "quote:cost", "file:read",
                    )])
                    await db.flush()
                    db.add_all([
                        User(id=uid, username=uid, password_hash="unused", tenant_id=tenant, is_active=True)
                        for uid, tenant in (
                            ("admin-a", "tenant-a"), ("admin-b", "tenant-b"),
                            ("user-a", "tenant-a"), ("user-b", "tenant-b"), ("dual-a", "tenant-a"),
                        )
                    ])
                    await db.flush()
                    db.add_all([RolePermission(role_code=role, permission_code=permission)
                                for role, permission in (
                                    ("iam_admin", "iam:manage"), ("iam_admin", "agent:invoke"),
                                    ("shared", "agent:invoke"), ("shared", "quote:read"),
                                    ("actor-extra", "quote:read"), ("actor-extra", "file:read"),
                                    ("privileged", "quote:cost"),
                                )])
                    db.add_all([UserRole(user_id=uid, role_code=role) for uid, role in (
                        ("admin-a", "iam_admin"), ("admin-a", "actor-extra"), ("admin-b", "iam_admin"),
                        ("user-a", "shared"), ("user-b", "shared"),
                        ("dual-a", "shared"), ("dual-a", "actor-extra"),
                    )])
                    await db.commit()
                    yield db
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_role_overrides_are_tenant_scoped_and_reflected_in_principals(tenant_iam_db):
    db = tenant_iam_db
    users = UserService(db)
    iam = IamService(db)
    actor = await users.get_principal("admin-a")

    await iam.grant_role_permission(actor, "shared", "file:read", "test-grant")
    await db.commit()
    assert "file:read" in (await users.get_principal("user-a")).permissions
    assert "file:read" not in (await users.get_principal("user-b")).permissions

    await iam.revoke_role_permission(actor, "shared", "quote:read", "test-revoke")
    await db.commit()
    assert "quote:read" not in (await users.get_principal("user-a")).permissions
    assert "quote:read" in (await users.get_principal("user-b")).permissions
    # Another role still grants this permission within the same tenant.
    assert "quote:read" in (await users.get_principal("dual-a")).permissions

    # Base permissions remain unchanged for other tenants and for future defaults.
    base = (await db.scalars(select(RolePermission.permission_code).where(
        RolePermission.role_code == "shared"
    ))).all()
    assert set(base) == {"agent:invoke", "quote:read"}
    listed = {u["user_id"]: u for u in await iam.list_tenant_users(actor)}
    assert "file:read" in listed["user-a"]["permissions"]
    assert "quote:read" not in listed["user-a"]["permissions"]
    assert "user-b" not in listed
    roles = {r["code"]: r for r in (await iam.list_roles_and_permissions(actor))["roles"]}
    assert "file:read" in roles["shared"]["permissions"]
    assert "quote:read" not in roles["shared"]["permissions"]

    await iam.grant_role_permission(actor, "shared", "quote:read", "test-restore")
    await db.commit()
    assert "quote:read" in (await users.get_principal("user-a")).permissions


async def test_admin_cannot_grant_permissions_they_do_not_have(tenant_iam_db):
    db = tenant_iam_db
    actor = await UserService(db).get_principal("admin-a")
    iam = IamService(db)
    assert "quote:cost" not in actor.permissions
    with pytest.raises(IamServiceError) as exc:
        await iam.grant_role_permission(actor, "shared", "quote:cost", "test-escalate")
    assert exc.value.status_code == 403
    with pytest.raises(IamServiceError) as exc:
        await iam.assign_role(actor, "user-a", "privileged", "test-escalate-role")
    assert exc.value.status_code == 403
    with pytest.raises(IamServiceError) as exc:
        await iam.assign_role(actor, "user-b", "shared", "test-cross-tenant")
    assert exc.value.status_code == 404
    assert "quote:cost" not in (await UserService(db).get_principal("user-a")).permissions
    assert not (await db.scalars(select(TenantRolePermissionOverride).where(
        TenantRolePermissionOverride.tenant_id == "tenant-a",
        TenantRolePermissionOverride.permission_code == "quote:cost",
    ))).all()


async def test_admin_cannot_lock_themselves_out(tenant_iam_db):
    db = tenant_iam_db
    actor = await UserService(db).get_principal("admin-a")
    iam = IamService(db)
    with pytest.raises(IamServiceError) as exc:
        await iam.revoke_role(actor, "admin-a", "iam_admin", "test-lockout-role")
    assert exc.value.status_code == 409
    with pytest.raises(IamServiceError) as exc:
        await iam.revoke_role_permission(actor, "iam_admin", "iam:manage", "test-lockout-permission")
    assert exc.value.status_code == 409
    assert "iam:manage" in (await UserService(db).get_principal("admin-a")).permissions
    assert "iam:manage" in (await UserService(db).get_principal("admin-b")).permissions


async def test_custom_admin_role_cannot_be_removed_from_self(tenant_iam_db):
    db = tenant_iam_db
    db.add(RolePermission(role_code="privileged", permission_code="iam:manage"))
    db.add(UserRole(user_id="admin-b", role_code="privileged"))
    original = await db.get(UserRole, ("admin-b", "iam_admin"))
    await db.delete(original)
    await db.commit()

    actor = await UserService(db).get_principal("admin-b")
    assert actor.roles == ("privileged",)
    assert "iam:manage" in actor.permissions
    with pytest.raises(IamServiceError) as exc:
        await IamService(db).revoke_role(actor, "admin-b", "privileged", "test-custom-lockout")
    assert exc.value.status_code == 409
    assert "iam:manage" in (await UserService(db).get_principal("admin-b")).permissions
