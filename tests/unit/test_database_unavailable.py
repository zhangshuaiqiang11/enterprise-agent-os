import httpx
import pytest
from sqlalchemy.exc import OperationalError, TimeoutError as DatabasePoolTimeout

from apps.admin_api.main import app, UserService

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("failure", [
    OperationalError("private query", {}, Exception("private connection details")),
    DatabasePoolTimeout("private pool details"),
])
async def test_login_database_outage_returns_safe_503(monkeypatch, failure):
    async def unavailable(*args, **kwargs):
        raise failure

    monkeypatch.setattr(UserService, "authenticate", unavailable)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/auth/login", json={"username": "test", "password": "test"})
    assert response.status_code == 503
    assert response.json()["code"] == "DB_UNAVAILABLE"
    assert response.headers.get("x-request-id")
    assert "private" not in response.text
