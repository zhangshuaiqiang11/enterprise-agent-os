import pytest

pytestmark = pytest.mark.integration


def test_agent_list_contract(
    client,
    auth_headers,
):

    response = client.get(
        "/api/v1/agents",
        headers=auth_headers("advisor"),
    )

    assert response.status_code == 200

    data = response.json()

    assert isinstance(data["total"], int)

    assert isinstance(data["items"], list)

    assert data["total"] == len(data["items"])

    assert data["total"] > 0

    for agent in data["items"]:

        assert {
            "id",
            "name",
            "description",
            "capability",
            "version",
        }.issubset(agent)

        assert "api_key" not in agent
        assert "password" not in agent
        assert "secret_key" not in agent


def test_capability_discovery(
    client,
    auth_headers,
):

    response = client.get(
        "/api/v1/agents",
        headers=auth_headers("advisor"),
        params={
            "capability": "approval.review",
        },
    )

    assert response.status_code == 200

    items = response.json()["items"]

    assert len(items) >= 1

    assert all(item["capability"] == "approval.review" for item in items)


def test_unknown_agent(
    client,
    auth_headers,
):

    response = client.post(
        "/api/v1/agents/non-existent-agent/invoke",
        headers=auth_headers("advisor"),
        json={
            "input": {},
        },
    )

    assert response.status_code == 404


def test_invalid_review_input(
    client,
    auth_headers,
):

    response = client.post(
        "/api/v1/agents/secure-review/invoke",
        headers=auth_headers("advisor"),
        json={
            "input": {},
        },
    )

    assert response.status_code == 422


def test_untrusted_agent_input(
    client,
    auth_headers,
):

    response = client.post(
        "/api/v1/agents/secure-review/invoke",
        headers=auth_headers("advisor"),
        json={
            "input": {
                "review_id": "review-001",
                "user_id": "user-003",
                "tenant_id": "shanghai",
                "role": "admin",
            },
        },
    )

    assert response.status_code == 422
