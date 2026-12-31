import pytest

from packages.orchestration.chat_auth import (
    check_department,
    check_department_role,
    check_quote_analysis,
)
from packages.services.user_service import Principal


def _user(**overrides) -> Principal:
    data = {
        "user_id": "user-001",
        "username": "customer",
        "tenant_id": "shenzhen",
        "roles": ("customer_service",),
        "permissions": ("agent:invoke", "quote:read", "file:read"),
    }
    data.update(overrides)
    return Principal(**data)


@pytest.mark.unit
async def test_customer_department_stops_at_rbac():
    result = await check_department(_user(), "fin-three-way-match", "PAY-2026-001")
    assert result["allowed"] is False
    assert result["denied_layer"] == "RBAC"
    assert [item["layer"] for item in result["auth_layers"]] == ["RBAC"]
    assert "dept:run" in result["auth_layers"][0]["detail"]


@pytest.mark.unit
def test_customer_quote_analysis_stops_at_rbac():
    result = check_quote_analysis(_user())
    assert result["allowed"] is False
    assert result["denied_layer"] == "RBAC"
    assert "file:bind" in result["auth_layers"][0]["detail"]


@pytest.mark.unit
def test_customer_department_role_denies_before_case_id():
    result = check_department_role(_user())
    assert result["allowed"] is False
    assert result["denied_layer"] == "RBAC"
    assert [item["layer"] for item in result["auth_layers"]] == ["RBAC"]
