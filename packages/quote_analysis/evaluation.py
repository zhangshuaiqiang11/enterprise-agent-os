"""Deterministic checks for a generated report against its authorized inputs."""

from dataclasses import dataclass

EVALUATOR_VERSION = "quote-report-v1"


@dataclass(frozen=True)
class Evaluation:
    checks: dict[str, bool]
    expected: dict

    @property
    def passed(self) -> bool:
        return all(self.checks.values())

    def as_event(self) -> dict:
        return {
            "version": EVALUATOR_VERSION,
            "verdict": "pass" if self.passed else "fail",
            "checks": self.checks,
        }


def grade_report(prepared: dict, manifest: list[str], policy_file: str, audited: dict) -> Evaluation:
    rows = prepared["rows"]
    policy = prepared["policy"]
    ids = [row["id"] for row in rows]
    expected = {
        "row_count": len(rows),
        "total_cents": sum(row["price_cents"] for row in rows),
        "review_quote_ids": [
            row["id"] for row in rows if row["price_cents"] > policy["threshold_cents"]
        ],
    }
    candidate = audited.get("analysis")
    fields_ok = isinstance(candidate, dict) and candidate.keys() == expected.keys()
    checks = {
        "attachment_integrity": audited.get("all_verified") is True,
        "manifest_coverage": len(ids) == len(manifest) and set(ids) == set(manifest),
        "policy_reference": (
            policy.get("file_id") == policy_file
            and bool(policy.get("rag_trace") and policy.get("id") and policy.get("sha256"))
            and type(policy.get("page")) is int and policy["page"] >= 1
            and type(policy.get("version")) is int and policy["version"] >= 1
        ),
        "report_schema": fields_ok,
    }
    candidate = candidate if isinstance(candidate, dict) else {}
    for field, target in expected.items():
        value = candidate.get(field)
        checks[field] = type(value) is type(target) and value == target
    return Evaluation(checks, expected)
