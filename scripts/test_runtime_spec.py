from pydantic import ValidationError

from packages.registry.runtime_spec import (
    ReviewRuntimeSpec,
)

valid_spec = {
    "schema_version": "1.0",
    "agent_id": "review-en",
    "runtime_template": "aegra-review-v1",
    "graph_id": "secure-review",
    "language": "en-US",
    "timeout_seconds": 30,
    "enabled": True,
}


def check_invalid(
    name: str,
    changes: dict,
):

    data = {
        **valid_spec,
        **changes,
    }

    try:

        ReviewRuntimeSpec.model_validate(data)

    except ValidationError as exc:

        print(f"PASS | {name} | " f"{exc.errors()[0]['type']}")

        return

    raise AssertionError(f"{name} should have been rejected")


def main():

    spec = ReviewRuntimeSpec.model_validate(valid_spec)

    print("PASS | Valid specification")
    print(spec.model_dump_json(indent=2))

    check_invalid(
        "Negative timeout",
        {
            "timeout_seconds": -100,
        },
    )

    check_invalid(
        "Excessive timeout",
        {
            "timeout_seconds": 3600,
        },
    )

    check_invalid(
        "Unknown graph",
        {
            "graph_id": "other-agent",
        },
    )

    check_invalid(
        "Unsupported language",
        {
            "language": "ja-JP",
        },
    )

    check_invalid(
        "Unexpected field",
        {
            "admin": True,
        },
    )

    check_invalid(
        "Invalid enabled type",
        {
            "enabled": "false",
        },
    )

    print("\nAll specification tests passed.")


if __name__ == "__main__":
    main()
