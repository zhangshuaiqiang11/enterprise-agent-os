from unittest.mock import AsyncMock

import pytest

from packages.services.iam_service import IamService, IamServiceError, require_iam_admin
from packages.services.user_service import Principal


@pytest.mark.security
def test_require_iam_admin_blocks_non_admin():
    normal = Principal(
        user_id="user-001",
        username="customer",
        tenant_id="shenzhen",
        roles=("customer_service",),
        permissions=("agent:invoke", "file:read"),
    )
    with pytest.raises(IamServiceError) as exc:
        require_iam_admin(normal)
    assert exc.value.status_code == 403


@pytest.mark.security
async def test_revoke_locked_admin_permission_is_blocked():
    admin = Principal(
        user_id="user-002",
        username="advisor",
        tenant_id="shenzhen",
        roles=("advisor", "iam_admin"),
        permissions=("agent:invoke", "iam:manage"),
    )
    service = IamService(AsyncMock())
    with pytest.raises(IamServiceError) as exc:
        await service.revoke_role_permission(
            actor=admin,
            role_code="iam_admin",
            permission_code="iam:manage",
            request_id="req-1",
        )
    assert exc.value.code == "LOCKED_PERMISSION"
    assert exc.value.status_code == 409
