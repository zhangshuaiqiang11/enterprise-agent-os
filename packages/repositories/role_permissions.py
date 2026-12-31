"""Resolve shared role defaults with tenant-specific permission overrides."""
from collections import defaultdict
from sqlalchemy import select
from packages.database.models import RolePermission, TenantRolePermissionOverride


async def effective_role_permissions(db, tenant_id: str) -> dict[str, set[str]]:
    result = defaultdict(set)
    for role, permission in (await db.execute(select(
        RolePermission.role_code, RolePermission.permission_code
    ))).all():
        result[role].add(permission)
    overrides = (await db.execute(select(TenantRolePermissionOverride).where(
        TenantRolePermissionOverride.tenant_id == tenant_id
    ))).scalars()
    for row in overrides:
        if row.enabled:
            result[row.role_code].add(row.permission_code)
        else:
            result[row.role_code].discard(row.permission_code)
    return dict(result)
