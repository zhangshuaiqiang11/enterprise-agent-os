import pytest

from packages.governance.rollout import (
    choose_version,
)

pytestmark = pytest.mark.unit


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


def test_same_user_should_be_stable():

    results = [route("user-002", 10) for _ in range(100)]

    versions = {item.version for item in results}

    buckets = {item.bucket for item in results}

    assert len(versions) == 1

    assert len(buckets) == 1


@pytest.mark.parametrize(
    "percentage,expected",
    [
        (0, "1.0.0"),
        (100, "1.1.0"),
    ],
)
def test_rollout_boundary(
    percentage,
    expected,
):

    result = route(
        "user-002",
        percentage,
    )

    assert result.version == expected


@pytest.mark.parametrize(
    "percentage",
    [-1, 101, 999],
)
def test_invalid_percentage(
    percentage,
):

    with pytest.raises(ValueError):

        route(
            "user-002",
            percentage,
        )


def test_canary_expansion():

    users = [f"user-{i}" for i in range(10000)]

    canary_10 = {user for user in users if route(user, 10).channel == "canary"}

    canary_30 = {user for user in users if route(user, 30).channel == "canary"}

    assert canary_10.issubset(canary_30)


def test_rollout_distribution():

    total = 10000

    count = sum(
        route(
            f"user-{i}",
            10,
        ).channel
        == "canary"
        for i in range(total)
    )

    ratio = count / total

    assert 0.08 <= ratio <= 0.12
