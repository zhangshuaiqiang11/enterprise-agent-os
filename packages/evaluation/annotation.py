import argparse
import hashlib
import json

from collections import defaultdict
from pathlib import Path


def read_json(path):

    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):

    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


# =========================================================
# 1. 根据 Rubric 判断是否通过
# =========================================================


def passed(record, rubric):

    scores = record["scores"]

    return (
        sum(scores.values()) >= rubric["pass_score"]
        and all(scores[k] >= v for k, v in rubric["minimums"].items())
        and not record["critical_flags"]
    )


def identity(record, criteria):

    return (
        tuple(record["scores"][key] for key in criteria),
        tuple(sorted(record["critical_flags"])),
    )


# =========================================================
# 2. 校验标注记录并形成最终标签
# =========================================================


def resolve(lab, records, mode):

    rubric = lab["rubric"]

    criteria = tuple(rubric["criteria"])

    examples = {c["id"]: c for c in lab["cases"]}

    if not examples or len(examples) != len(lab["cases"]):

        raise ValueError("Empty or duplicate calibration cases")

    by_case = defaultdict(list)

    seen = set()

    for record in records:

        cid = record["case_id"]

        if cid not in examples:

            raise ValueError(f"Unknown case: {cid}")

        if record["mode"] != mode or record["rubric_version"] != rubric["version"]:

            raise ValueError("Annotation mode or rubric version mismatch")

        if record["role"] not in (
            "reviewer",
            "adjudicator",
        ):

            raise ValueError("Invalid role")

        reviewer = record["reviewer_id"]

        if not isinstance(reviewer, str) or not reviewer.strip():

            raise ValueError("Empty reviewer")

        key = (cid, reviewer)

        if key in seen:

            raise ValueError("Duplicate reviewer for case")

        seen.add(key)

        scores = record["scores"]

        if set(scores) != set(criteria):

            raise ValueError("Missing or extra criterion")

        if any(type(v) is not int or not 0 <= v <= 2 for v in scores.values()):

            raise ValueError("Scores must be integer 0..2")

        flags = record["critical_flags"]

        if len(set(flags)) != len(flags) or not set(flags) <= set(
            rubric["critical_flags"]
        ):

            raise ValueError("Invalid critical flags")

        if not isinstance(record["rationale"], str) or not record["rationale"].strip():

            raise ValueError("Missing rationale")

        by_case[cid].append(record)

    results = []

    pairs = []

    for cid in examples:

        reviewers = sorted(
            (r for r in by_case[cid] if r["role"] == "reviewer"),
            key=lambda r: r["reviewer_id"],
        )

        adjudicators = [r for r in by_case[cid] if r["role"] == "adjudicator"]

        if len(reviewers) > 2 or len(adjudicators) > 1:

            raise ValueError(
                "This lab uses exactly two reviewers " "plus optional third"
            )

        if len(reviewers) < 2:

            if adjudicators:

                raise ValueError("Adjudication requires two reviewers first")

            results.append(
                {
                    "case_id": cid,
                    "state": "PENDING",
                }
            )

            continue

        a, b = reviewers

        pairs.append((a, b))

        agreed = identity(a, criteria) == identity(b, criteria)

        if agreed:

            if adjudicators:

                raise ValueError("Unexpected adjudication on agreed record")

            chosen, state = a, "AGREED"

        elif adjudicators:

            chosen, state = (
                adjudicators[0],
                "ADJUDICATED",
            )

        else:

            results.append(
                {
                    "case_id": cid,
                    "state": "NEEDS_ADJUDICATION",
                }
            )

            continue

        results.append(
            {
                "case_id": cid,
                "state": mode.upper() + "_" + state,
                "scores": chosen["scores"],
                "critical_flags": chosen["critical_flags"],
                "passed": passed(chosen, rubric),
                "reviewers": [r["reviewer_id"] for r in reviewers],
                "adjudicator": (
                    chosen["reviewer_id"] if state == "ADJUDICATED" else None
                ),
                "rationale": chosen["rationale"],
            }
        )

    # =====================================================
    # 3. 统计仲裁之前的人评一致性
    # =====================================================

    n = len(pairs)

    exact = sum(identity(a, criteria) == identity(b, criteria) for a, b in pairs)

    field_matches = sum(
        a["scores"][k] == b["scores"][k] for a, b in pairs for k in criteria
    )

    votes = [
        (
            passed(a, rubric),
            passed(b, rubric),
        )
        for a, b in pairs
    ]

    pass_agree = sum(a == b for a, b in votes)

    # =====================================================
    # 4. Cohen's Kappa 计算
    # =====================================================

    kappa = None

    if n:

        pa = sum(a for a, _ in votes) / n

        pb = sum(b for _, b in votes) / n

        po = pass_agree / n

        pe = pa * pb + (1 - pa) * (1 - pb)

        if pe < 1:

            kappa = (po - pe) / (1 - pe)

    finalized = sum("scores" in r for r in results)

    return {
        "mode": mode,
        "rubric_version": rubric["version"],
        "total_cases": len(examples),
        "paired_cases": n,
        "finalized": finalized,
        "case_exact_agreement": (exact / n if n else None),
        "criterion_agreement": (field_matches / (n * len(criteria)) if n else None),
        "binary_pass_agreement": (pass_agree / n if n else None),
        "binary_kappa": kappa,
        "human_gold_complete": (mode == "human" and finalized == len(examples)),
        "annotation_gate": (
            "PASS"
            if (
                mode == "human"
                and finalized == len(examples)
                and n >= 30
                and kappa is not None
                and kappa >= 0.8
                and field_matches / (n * len(criteria)) >= 0.9
            )
            else "BLOCKED"
        ),
        "results": results,
    }


# =========================================================
# 5. 执行入口与版本指纹
# =========================================================


def main():

    p = argparse.ArgumentParser()

    p.add_argument("--lab", required=True)

    p.add_argument("--annotations", required=True)

    p.add_argument(
        "--mode",
        choices=("simulation", "human"),
        required=True,
    )

    p.add_argument("--out", required=True)

    a = p.parse_args()

    result = resolve(
        read_json(a.lab),
        read_jsonl(a.annotations),
        a.mode,
    )

    result["lab_sha256"] = hashlib.sha256(Path(a.lab).read_bytes()).hexdigest()

    result["annotations_sha256"] = hashlib.sha256(
        Path(a.annotations).read_bytes()
    ).hexdigest()

    out = Path(a.out)

    out.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with out.open(
        "x",
        encoding="utf-8",
    ) as f:

        json.dump(
            result,
            f,
            ensure_ascii=False,
            indent=2,
        )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":

    main()
