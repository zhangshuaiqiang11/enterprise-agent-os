import os

import httpx
import pytest

from dotenv import load_dotenv

load_dotenv()


ADMIN_URL = "http://127.0.0.1:18000"

RUNTIME_URL = "http://127.0.0.1:12026"


LAB_USERS = {
    "advisor": "LAB_ADVISOR_PASSWORD",
    "customer": "LAB_CUSTOMER_PASSWORD",
    "shanghai": "LAB_SHANGHAI_PASSWORD",
}


@pytest.fixture(scope="session")
def client():

    with httpx.Client(
        base_url=ADMIN_URL,
        timeout=60,
        trust_env=False,
        follow_redirects=False,
    ) as http_client:

        yield http_client


@pytest.fixture(scope="session")
def runtime_client():

    with httpx.Client(
        base_url=RUNTIME_URL,
        timeout=60,
        trust_env=False,
        follow_redirects=False,
    ) as http_client:

        yield http_client


@pytest.fixture
def auth_headers(client):

    cache = {}

    def get_headers(username: str):

        if username in cache:
            return cache[username]

        password_env = LAB_USERS[username]

        response = client.post(
            "/api/v1/auth/login",
            json={
                "username": username,
                "password": os.environ[password_env],
            },
        )

        assert response.status_code == 200, (
            f"{username} login failed: " f"{response.status_code}"
        )

        token = response.json()["access_token"]

        headers = {"Authorization": f"Bearer {token}"}

        cache[username] = headers

        return headers

    return get_headers


@pytest.fixture
def runtime_headers(client, auth_headers):

    def get_headers(username: str):

        response = client.post(
            "/api/v1/auth/runtime-token",
            headers=auth_headers(username),
        )

        assert response.status_code == 200

        token = response.json()["access_token"]

        return {"Authorization": f"Bearer {token}"}

    return get_headers


@pytest.fixture
def start_review(client, auth_headers):

    def create(
        username: str = "advisor",
        review_id: str = "review-001",
    ):

        response = client.post(
            "/api/v1/agents/secure-review/invoke",
            headers=auth_headers(username),
            json={
                "input": {
                    "review_id": review_id,
                },
                "language": "zh-CN",
            },
        )

        assert response.status_code == 200, (
            f"Create review failed: "
            f"{response.status_code}, "
            f"request_id="
            f"{response.headers.get('x-request-id')}"
        )

        result = response.json()

        assert result["status"] == "waiting_input"

        assert result["thread_id"]

        return result["thread_id"]

    return create
