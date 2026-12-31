"""Create deduplicated, review-required regression candidates from an evaluation report.

Only identifiers and failed check names leave the report. No raw production prompts,
tool results, secrets or model-generated expected values are copied.
"""
import argparse
import hashlib
import json
from pathlib import Path


def candidates(report: dict, dataset_bytes: bytes) -> list[dict]:
    digest = hashlib.sha256(dataset_bytes).hexdigest()
    if report["dataset_sha256"] != digest:
        raise ValueError("Report/dataset fingerprint mismatch")
    dataset = json.loads(dataset_bytes)
    cases = {item["id"] for item in dataset["cases"]}
    rows = []
    seen = set()
    for row in report["rows"]:
        cid = row["case_id"]
        if cid not in cases:
            raise ValueError("Unknown report case")
        if row["status"] == "PASS":
            continue
        key = (digest, cid)
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "candidate_id": hashlib.sha256(f"{digest}:{cid}".encode()).hexdigest()[:24],
            "case_id": cid, "dataset_sha256": digest,
            "experiment_id": report["experiment_id"], "status": row["status"],
            "failed_fields": sorted({check["field"] for check in row.get("checks", []) if check["status"] != "PASS"}),
            "review_required": True,
        })
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    rows = candidates(json.loads(args.report.read_text()), args.dataset.read_bytes())
    # Deterministic candidate IDs allow later review to deduplicate across runs.
    args.out.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    print(f"{len(rows)} regression candidates awaiting review")


if __name__ == "__main__":
    main()
