"""Replay a small, reviewed contract set for the quotation report grader."""

import json
from copy import deepcopy

from packages.quote_analysis.evaluation import grade_report

PREPARED = {
    "rows": [{"id": "photo", "price_cents": 100000}, {"id": "video", "price_cents": 150050}],
    "policy": {
        "threshold_cents": 100000, "file_id": "policy", "page": 1,
        "version": 1, "id": "clause", "sha256": "a" * 64, "rag_trace": "rag-demo",
    },
}
EXPECTED = {"row_count": 2, "total_cents": 250050, "review_quote_ids": ["video"]}


def replay() -> list[dict]:
    cases = (
        ("correct", {}, {}, {}, ()),
        ("off_by_one_cent", {"total_cents": 250049}, {}, {}, ("total_cents",)),
        ("equality_is_not_above", {"review_quote_ids": ["photo", "video"]},
         {}, {}, ("review_quote_ids",)),
        ("wrong_count", {"row_count": 1}, {}, {}, ("row_count",)),
        ("unexpected_field", {"unsupported_field": True}, {}, {}, ("report_schema",)),
        ("wrong_policy_file", {}, {"file_id": "other"}, {}, ("policy_reference",)),
        ("unverified_attachment", {}, {}, {"all_verified": False}, ("attachment_integrity",)),
        ("manifest_substitution", {}, {}, {"manifest": ["photo", "unseen"]}, ("manifest_coverage",)),
    )
    results = []
    for name, report_changes, policy_changes, extras, expected_failed in cases:
        prepared = deepcopy(PREPARED)
        prepared["policy"].update(policy_changes)
        candidate = {"all_verified": True, "analysis": {**EXPECTED, **report_changes}}
        manifest = extras.get("manifest", ["photo", "video"])
        candidate.update({key: value for key, value in extras.items() if key != "manifest"})
        grade = grade_report(prepared, manifest, "policy", candidate)
        failed = [key for key, value in grade.checks.items() if not value]
        results.append({
            "case": name, "expected_failed": list(expected_failed), "observed_failed": failed,
            "correct": set(failed) == set(expected_failed),
        })
    return results


if __name__ == "__main__":
    cases = replay()
    print(json.dumps({"cases": cases, "correct": sum(row["correct"] for row in cases)},
                     ensure_ascii=False, indent=2))
    raise SystemExit(0 if all(row["correct"] for row in cases) else 1)
