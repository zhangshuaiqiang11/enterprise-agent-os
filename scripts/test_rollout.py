from packages.governance.rollout import (
    choose_version,
)


def route(
    user_id: str,
    percentage: int,
):

    return choose_version(
        tenant_id="shenzhen",
        user_id=user_id,
        agent_id="review-en",
        stable_version="1.0.0",
        candidate_version="1.1.0",
        canary_percent=percentage,
    )


def main():

    print("=== Stable routing ===")

    results = [route("user-002", 10) for _ in range(100)]

    decisions = {(item.version, item.bucket) for item in results}

    assert len(decisions) == 1

    print("Requests:", len(results))
    print("Unique decisions:", len(decisions))
    print("User bucket:", results[0].bucket)
    print("Version:", results[0].version)

    print("\n=== Distribution test ===")

    users = [f"user-{i:05d}" for i in range(10000)]

    previous = set()

    for percentage in [
        0,
        5,
        10,
        20,
        50,
        100,
    ]:

        canary_users = {
            user
            for user in users
            if route(
                user,
                percentage,
            ).channel
            == "canary"
        }

        assert previous.issubset(canary_users)

        if percentage == 0:
            assert len(canary_users) == 0

        if percentage == 100:
            assert len(canary_users) == len(users)

        actual = len(canary_users) / len(users) * 100

        print(
            f"Target={percentage:3d}% "
            f"Actual={actual:6.2f}% "
            f"Users={len(canary_users)}"
        )

        previous = canary_users

    print("\n=== Rollback test ===")

    for user in users:

        decision = route(user, 0)

        assert decision.version == "1.0.0"

    print("PASS | All users returned to stable")

    print("\n=== Invalid policy test ===")

    try:

        route("user-002", 120)

    except ValueError:

        print("PASS | Invalid percentage rejected")

    else:

        raise AssertionError("Invalid percentage accepted")

    print("\nAll rollout tests passed.")


if __name__ == "__main__":
    main()
