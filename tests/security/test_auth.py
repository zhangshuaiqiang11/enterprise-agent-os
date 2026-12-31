import pytest

pytestmark = pytest.mark.security


def test_missing_token(client):

    response = client.get("/api/v1/auth/me")

    assert response.status_code == 401


def test_invalid_token(client):

    response = client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": "Bearer invalid-token",
        },
    )

    assert response.status_code == 401


def test_wrong_password(client):

    response = client.post(
        "/api/v1/auth/login",
        json={
            "username": "advisor",
            "password": "local-test-wrong-password",
        },
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    "username,tenant_id",
    [
        ("advisor", "shenzhen"),
        ("customer", "shenzhen"),
        ("shanghai", "shanghai"),
    ],
)
def test_identity_contract(
    client,
    auth_headers,
    username,
    tenant_id,
):

    response = client.get(
        "/api/v1/auth/me",
        headers=auth_headers(username),
    )

    assert response.status_code == 200

    data = response.json()

    assert "request_id" in data
    assert "user" in data

    user = data["user"]

    assert user["username"] == username

    assert user["tenant_id"] == tenant_id

    assert isinstance(user["roles"], list)

    assert isinstance(user["permissions"], list)

    assert isinstance(user["display_name"], str)

    assert isinstance(user["tenant_name"], str)

    assert isinstance(user["role_items"], list)

    assert isinstance(user["permission_items"], list)

    assert "password" not in user

    assert "password_hash" not in user


def test_request_id(
    client,
    auth_headers,
):

    response = client.get(
        "/api/v1/auth/me",
        headers=auth_headers("advisor"),
    )

    assert response.status_code == 200

    request_id = response.headers.get("x-request-id")

    assert request_id

    assert request_id == response.json()["request_id"]


def test_admin_token_cannot_access_runtime(
    runtime_client,
    auth_headers,
):

    response = runtime_client.post(
        "/threads",
        headers=auth_headers("advisor"),
        json={},
    )

    assert response.status_code == 401


def test_runtime_token_cannot_access_admin(
    client,
    runtime_headers,
):

    response = client.get(
        "/api/v1/auth/me",
        headers=runtime_headers("advisor"),
    )

    assert response.status_code == 401
