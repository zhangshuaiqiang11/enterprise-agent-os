import pytest

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "username,required,forbidden",
    [
        (
            "advisor",
            {"secure-review", "patent-planner"},
            set(),
        ),
        (
            "customer",
            {"patent-planner"},
            {"secure-review"},
        ),
        (
            "shanghai",
            {"secure-review"},
            {"patent-planner"},
        ),
    ],
)
def test_agent_visibility(
    client,
    auth_headers,
    username,
    required,
    forbidden,
):

    response = client.get(
        "/api/v1/agents",
        headers=auth_headers(username),
    )

    assert response.status_code == 200

    data = response.json()

    agent_ids = {item["id"] for item in data["items"]}

    assert required.issubset(agent_ids)

    assert forbidden.isdisjoint(agent_ids)


def test_customer_cannot_invoke_review(
    client,
    auth_headers,
):

    response = client.post(
        "/api/v1/agents/secure-review/invoke",
        headers=auth_headers("customer"),
        json={
            "input": {
                "review_id": "review-001",
            },
        },
    )

    assert response.status_code == 403


def test_shanghai_unknown_review_is_not_upstream_failure(
    client,
    auth_headers,
):

    response = client.post(
        "/api/v1/agents/secure-review/invoke",
        headers=auth_headers("shanghai"),
        json={
            "input": {
                "review_id": "测试",
            },
        },
    )

    assert response.status_code == 404

    assert response.json()["detail"] == "审批任务不存在"


def test_shanghai_cannot_invoke_patent(
    client,
    auth_headers,
):

    response = client.post(
        "/api/v1/agents/patent-planner/invoke",
        headers=auth_headers("shanghai"),
        json={
            "input": {
                "topic": "新能源汽车电池散热",
            },
        },
    )

    assert response.status_code == 404


def test_customer_cannot_read_reviews(
    client,
    auth_headers,
):

    response = client.get(
        "/api/v1/ops/reviews",
        headers=auth_headers("customer"),
    )

    assert response.status_code == 403


def test_cross_tenant_review_isolation(
    client,
    auth_headers,
    start_review,
):

    thread_id = start_review()

    response = client.get(
        "/api/v1/ops/reviews",
        headers=auth_headers("shanghai"),
    )

    assert response.status_code == 200

    thread_ids = {row["thread_id"] for row in response.json()["items"]}

    assert thread_id not in thread_ids

    denied = client.post(
        f"/api/v1/ops/reviews/{thread_id}/decision",
        headers=auth_headers("shanghai"),
        json={
            "decision": "approve",
        },
    )

    assert denied.status_code in {
        403,
        404,
    }

    owner = client.post(
        f"/api/v1/ops/reviews/{thread_id}/decision",
        headers=auth_headers("advisor"),
        json={
            "decision": "reject",
        },
    )

    assert owner.status_code == 200

    assert owner.json()["decision"] == "reject"
