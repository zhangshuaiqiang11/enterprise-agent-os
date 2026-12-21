from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "decision",
    [
        "approve",
        "reject",
    ],
)
def test_review_lifecycle(
    client,
    auth_headers,
    start_review,
    runtime_client,
    runtime_headers,
    decision,
):

    thread_id = start_review()

    headers = auth_headers("advisor")

    pending = client.get(
        "/api/v1/ops/reviews",
        headers=headers,
    )

    assert pending.status_code == 200

    pending_ids = {item["thread_id"] for item in pending.json()["items"]}

    assert thread_id in pending_ids

    response = client.post(
        f"/api/v1/ops/reviews/{thread_id}/decision",
        headers=headers,
        json={
            "decision": decision,
        },
    )

    assert response.status_code == 200

    result = response.json()

    assert result["status"] == "completed"

    assert result["decision"] == decision

    assert result["reviewed_by"] == "user-002"

    state_response = runtime_client.get(
        f"/threads/{thread_id}/state",
        headers=runtime_headers("advisor"),
    )

    assert state_response.status_code == 200

    state = state_response.json()

    assert state["values"]["decision"] == decision

    assert state["values"]["phase"] == "completed"

    assert not state.get("next")

    pending_after = client.get(
        "/api/v1/ops/reviews",
        headers=headers,
    )

    assert pending_after.status_code == 200

    remaining = {item["thread_id"] for item in pending_after.json()["items"]}

    assert thread_id not in remaining


def test_duplicate_review_submission(
    client,
    auth_headers,
    start_review,
):

    thread_id = start_review()

    headers = auth_headers("advisor")

    url = f"/api/v1/ops/reviews/" f"{thread_id}/decision"

    first = client.post(
        url,
        headers=headers,
        json={"decision": "approve"},
    )

    second = client.post(
        url,
        headers=headers,
        json={"decision": "reject"},
    )

    assert first.status_code == 200

    assert second.status_code == 409


@pytest.mark.concurrency
def test_concurrent_review_submission(
    client,
    auth_headers,
    start_review,
    runtime_client,
    runtime_headers,
):

    thread_id = start_review()

    headers = auth_headers("advisor")

    url = f"/api/v1/ops/reviews/" f"{thread_id}/decision"

    barrier = Barrier(
        parties=2,
        timeout=10,
    )

    def submit(decision: str):

        barrier.wait()

        response = client.post(
            url,
            headers=headers,
            json={
                "decision": decision,
            },
        )

        return {
            "decision": decision,
            "status": response.status_code,
            "request_id": response.headers.get("x-request-id"),
        }

    with ThreadPoolExecutor(max_workers=2) as executor:

        results = list(
            executor.map(
                submit,
                ["approve", "reject"],
            )
        )

    print("\nConcurrent results:", results)

    statuses = sorted(item["status"] for item in results)

    assert statuses == [200, 409]

    winner = next(item["decision"] for item in results if item["status"] == 200)

    response = runtime_client.get(
        f"/threads/{thread_id}/state",
        headers=runtime_headers("advisor"),
    )

    assert response.status_code == 200

    state = response.json()

    assert state["values"]["phase"] == "completed"

    assert state["values"]["decision"] == winner
