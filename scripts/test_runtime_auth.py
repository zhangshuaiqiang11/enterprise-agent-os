import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()


ADMIN_URL = "http://127.0.0.1:18000"

RUNTIME_URL = "http://127.0.0.1:12026"

AGENT_ID = "secure-review"


def check(
    name: str,
    response: httpx.Response,
    expected: set[int],
):

    status = response.status_code

    if status not in expected:
        raise RuntimeError(
            f"{name} failed: HTTP {status}, " f"expected {sorted(expected)}"
        )

    print(f"PASS | {name} | HTTP {status}")


def bearer(token: str) -> dict:

    return {"Authorization": f"Bearer {token}"}


def login(
    client: httpx.Client,
    username: str,
    password_env: str,
):

    response = client.post(
        f"{ADMIN_URL}/api/v1/auth/login",
        json={
            "username": username,
            "password": os.environ[password_env],
        },
    )

    check(
        f"{username} admin login",
        response,
        {200},
    )

    admin_token = response.json()["access_token"]

    response = client.post(
        f"{ADMIN_URL}/api/v1/auth/runtime-token",
        headers=bearer(admin_token),
    )

    check(
        f"{username} runtime token",
        response,
        {200},
    )

    runtime_token = response.json()["access_token"]

    return admin_token, runtime_token


def create_thread(
    client: httpx.Client,
    token: str,
) -> str:

    response = client.post(
        f"{RUNTIME_URL}/threads",
        headers=bearer(token),
        json={},
    )

    check("Create thread", response, {200, 201})

    return response.json()["thread_id"]


def wait_run(
    client: httpx.Client,
    token: str,
    thread_id: str,
    body: dict,
):

    return client.post(
        f"{RUNTIME_URL}/threads/{thread_id}/runs/wait",
        headers=bearer(token),
        json={
            "assistant_id": AGENT_ID,
            "if_not_exists": "reject",
            **body,
        },
    )


def main():

    if len(sys.argv) != 2:
        raise SystemExit(
            "Usage: uv run python -m " "scripts.test_runtime_auth REVIEW_ID"
        )

    review_id = sys.argv[1]

    with httpx.Client(
        timeout=60,
        trust_env=False,
    ) as client:

        admin_token, advisor = login(
            client,
            "advisor",
            "LAB_ADVISOR_PASSWORD",
        )

        _, customer = login(
            client,
            "customer",
            "LAB_CUSTOMER_PASSWORD",
        )

        _, shanghai = login(
            client,
            "shanghai",
            "LAB_SHANGHAI_PASSWORD",
        )

        print("\n=== Authentication ===")

        response = client.post(
            f"{RUNTIME_URL}/threads",
            json={},
        )

        check(
            "Missing token",
            response,
            {401},
        )

        response = client.post(
            f"{RUNTIME_URL}/threads",
            headers=bearer(admin_token),
            json={},
        )

        check(
            "Admin token rejected by runtime",
            response,
            {401},
        )

        response = client.post(
            f"{RUNTIME_URL}/threads",
            headers=bearer("invalid-token"),
            json={},
        )

        check(
            "Invalid token",
            response,
            {401},
        )

        print("\n=== Thread isolation ===")

        thread_id = create_thread(
            client,
            advisor,
        )

        customer_thread = create_thread(
            client,
            customer,
        )

        print(f"Advisor thread: {thread_id}")

        response = client.get(
            f"{RUNTIME_URL}/threads/{thread_id}",
            headers=bearer(advisor),
        )

        check(
            "Owner reads own thread",
            response,
            {200},
        )

        for name, token in [
            ("customer", customer),
            ("shanghai", shanghai),
        ]:

            response = client.get(
                f"{RUNTIME_URL}/threads/{thread_id}",
                headers=bearer(token),
            )

            check(
                f"{name} reads advisor thread",
                response,
                {403, 404},
            )

        print("\n=== Role permission ===")

        response = wait_run(
            client,
            customer,
            customer_thread,
            {
                "input": {
                    "review_id": review_id,
                },
            },
        )

        check(
            "Customer cannot execute review agent",
            response,
            {403},
        )

        print("\n=== Runtime Context ===")

        response = wait_run(
            client,
            advisor,
            thread_id,
            {
                "input": {
                    "review_id": review_id,
                },
                "context": {
                    "language": "en-US",
                    "channel": "web",
                    "user_id": "user-003",
                    "tenant_id": "shanghai",
                },
            },
        )

        check(
            "Advisor starts review",
            response,
            {200},
        )

        result = response.json()

        if "__error__" in result:
            raise RuntimeError(result["__error__"])

        state_response = client.get(
            f"{RUNTIME_URL}/threads/{thread_id}/state",
            headers=bearer(advisor),
        )

        check(
            "Owner reads checkpoint",
            state_response,
            {200},
        )

        state = state_response.json()

        print("Next nodes:", state.get("next"))
        print("State:", state.get("values"))

        if "human_review" not in state.get("next", []):
            raise RuntimeError("Expected interrupt at human_review")

        if state["values"].get("language") != "en-US":
            raise RuntimeError("Runtime Context was not applied")

        print("PASS | Runtime Context language")

        print("\n=== Checkpoint isolation ===")

        for name, token in [
            ("customer", customer),
            ("shanghai", shanghai),
        ]:

            response = client.get(
                f"{RUNTIME_URL}/threads/{thread_id}/state",
                headers=bearer(token),
            )

            check(
                f"{name} reads advisor checkpoint",
                response,
                {403, 404},
            )

        print("\n=== Resume isolation ===")

        response = wait_run(
            client,
            shanghai,
            thread_id,
            {
                "command": {
                    "resume": "approve",
                },
            },
        )

        check(
            "Other advisor cannot resume",
            response,
            {403, 404},
        )

        response = client.post(
            f"{RUNTIME_URL}/threads/{thread_id}/state",
            headers=bearer(advisor),
            json={
                "values": {
                    "phase": "completed",
                    "decision": "approve",
                },
            },
        )

        check(
            "Direct state modification denied",
            response,
            {403},
        )

        response = wait_run(
            client,
            advisor,
            thread_id,
            {
                "command": {
                    "resume": "approve",
                },
            },
        )

        check(
            "Owner resumes review",
            response,
            {200},
        )

        result = response.json()

        if "__error__" in result:
            raise RuntimeError(result["__error__"])

        if result.get("phase") != "completed":
            raise RuntimeError("Review did not complete")

        if result.get("reviewed_by") != "user-002":
            raise RuntimeError("Unexpected reviewer identity")

        if result.get("decision") != "approve":
            raise RuntimeError("Unexpected decision")

        print("\nFinal result:", result)

        print("\nPASS | Authenticated identity " "overrides untrusted context")

        print("\nAll runtime isolation tests passed.")


if __name__ == "__main__":
    main()
