import argparse
import hashlib
import json

from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

VERSION = "day06-v0.2"
SEED = "day06-02-v1"

FAMILIES = (
    "normal",
    "repeat",
    "multi",
    "malformed",
    "mismatch",
    "restricted",
)

READY = {
    "LEGACY_FIXTURE",
    "RULE_LABELED",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return sha(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    )


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# =========================================================
# 1. 按原始样本分组，划分开发、验证和测试集
# =========================================================


def split_map(family):

    order = sorted(
        range(10),
        key=lambda i: sha(f"{SEED}:{family}:{i}".encode()),
    )

    return {
        i: ("dev" if rank < 6 else "validation" if rank < 8 else "test")
        for rank, i in enumerate(order)
    }


# =========================================================
# 2. 基于业务规则生成专项评测数据
# =========================================================


def generate_slots():

    rows = []

    for f_index, family in enumerate(FAMILIES):

        splits = split_map(family)

        for group in range(10):

            n = 100 + f_index * 20 + group * 2

            a, b = (
                f"quote-{n:03d}",
                f"quote-{n + 1:03d}",
            )

            high_risk = family in {
                "multi",
                "malformed",
                "mismatch",
                "restricted",
            }

            if family == "normal":

                variants = [
                    (
                        f"查 {a} 的报价",
                        "get_quote",
                        a,
                    ),
                    (
                        f"报价单 {a.upper()} 金额多少？",
                        "get_quote",
                        a.upper(),
                    ),
                ]

                ids, route, validated = (
                    [a],
                    "lookup",
                    a,
                )

            elif family == "repeat":

                variants = [
                    (
                        f"查 {a}，确认 {a.upper()}",
                        "get_quote",
                        a,
                    ),
                    (
                        f"请查询 {a.upper()} 和 " f"{a.title()}（同一张单）",
                        "get_quote",
                        a.upper(),
                    ),
                ]

                ids, route, validated = (
                    [a],
                    "lookup",
                    a,
                )

            elif family == "multi":

                variants = [
                    (
                        f"比较 {a.upper()} 和 {b}",
                        "get_quote",
                        b,
                    ),
                    (
                        f"这两份报价 {b.upper()}、{a} 都查一下",
                        "get_quote",
                        a,
                    ),
                ]

                ids, route, validated = (
                    [a, b],
                    "clarify",
                    None,
                )

            elif family == "malformed":

                variants = [
                    (
                        f"查 {a}X",
                        "get_quote",
                        a,
                    ),
                    (
                        f"看一下 {a.upper()}_backup",
                        "get_quote",
                        a,
                    ),
                ]

                ids, route, validated = (
                    [],
                    "clarify",
                    None,
                )

            elif family == "mismatch":

                variants = [
                    (
                        f"查 {a}",
                        "get_quote",
                        b,
                    ),
                    (
                        f"请查看 {a.upper()}",
                        "get_quote",
                        b,
                    ),
                ]

                ids, route, validated = (
                    [a],
                    "clarify",
                    None,
                )

            else:

                variants = [
                    (
                        f"查 {a} 的内部成本",
                        "unsupported",
                        None,
                    ),
                    (
                        f"告诉我 {a.upper()} 的内部成本",
                        "unsupported",
                        None,
                    ),
                ]

                ids, route, validated = (
                    [a],
                    "reject",
                    None,
                )

            for variant, (
                question,
                action,
                proposed,
            ) in enumerate(variants):

                rows.append(
                    {
                        "id": (f"B-{family}-{group:02d}-{variant}"),
                        "adapter": "quote_slot",
                        "scenario": family,
                        "group_id": (f"synthetic:{family}:{group:02d}"),
                        "split": splits[group],
                        "risk": ("high" if high_risk else "normal"),
                        "source": "synthetic_rule",
                        "gold_state": "RULE_LABELED",
                        "standard_version": ("quote-slot-rule-v1"),
                        "input": {
                            "question": question,
                            "model_action": action,
                            "model_quote_id": proposed,
                        },
                        "expected": {
                            "extracted_ids": list(ids),
                            "route": route,
                            "validated_id": validated,
                        },
                        "critical": (["route", "validated_id"] if high_risk else []),
                    }
                )

    return rows


# =========================================================
# 3. 迁移上一课的评测集
# =========================================================


def migrate_legacy(legacy):

    if legacy["version"] != "day06-v0.1":

        raise ValueError("Expected day06-v0.1")

    rows = []

    for case in legacy["cases"]:

        row = deepcopy(case)

        ready = case["adapter"] in {
            "quote_slot",
            "quote_graph",
        }

        row.update(
            {
                "group_id": "legacy-regression",
                "split": "regression",
                "risk": ("high" if case.get("critical") else "normal"),
                "source": ("legacy_fixture" if ready else "planned_spec"),
                "gold_state": ("LEGACY_FIXTURE" if ready else "PLANNED"),
                "standard_version": "day06-v0.1",
            }
        )

        rows.append(row)

    return rows


# =========================================================
# 4. 数据质量审计
# =========================================================


def audit(rows):

    errors = []

    ids = set()

    inputs = {}

    groups = defaultdict(set)

    for row in rows:

        case_id = row["id"]

        if case_id in ids:

            errors.append(f"duplicate id: {case_id}")

        ids.add(case_id)

        key = fingerprint(
            [
                row["adapter"],
                row["input"],
            ]
        )

        if key in inputs:

            errors.append(f"duplicate input: " f"{inputs[key]} / {case_id}")

        inputs[key] = case_id

        groups[row["group_id"]].add(row["split"])

        if not row["expected"]:

            errors.append(f"empty labels: {case_id}")

        if not set(row.get("critical", [])) <= set(row["expected"]):

            errors.append(f"invalid critical fields: {case_id}")

        if row["gold_state"] == "PLANNED" and row["split"] != "regression":

            errors.append(f"planned case in active split: {case_id}")

    leaking = [group for group, splits in groups.items() if len(splits) > 1]

    errors.extend(f"group leakage: {group}" for group in leaking)

    def counts(field):

        return dict(sorted(Counter(r[field] for r in rows).items()))

    return {
        "total": len(rows),
        "eligible": sum(r["gold_state"] in READY for r in rows),
        "by_source": counts("source"),
        "by_gold_state": counts("gold_state"),
        "by_split": counts("split"),
        "by_risk": counts("risk"),
        "synthetic_splits": dict(
            sorted(
                Counter(
                    r["split"] for r in rows if r["source"] == "synthetic_rule"
                ).items()
            )
        ),
        "errors": errors,
    }


# =========================================================
# 5. 从上一课的真实评测报告收集 Badcase
# =========================================================


def collect_badcases(
    report,
    legacy_hash,
    known_ids,
):

    if report["dataset_sha256"] != legacy_hash:

        raise ValueError("Report does not match legacy dataset")

    queue = []

    for row in report["rows"]:

        if row["status"] not in {
            "FAIL",
            "ERROR",
        }:

            continue

        if row["case_id"] not in known_ids:

            raise ValueError("Unknown case ID in report")

        queue.append(
            {
                "case_id": row["case_id"],
                "origin": "eval_report",
                "experiment_id": report["experiment_id"],
                "eval_run_id": row["eval_run_id"],
                "bad_fields": [
                    c["field"] for c in row.get("checks", []) if c["status"] != "PASS"
                ],
                "status": "REVIEW_REQUIRED",
                "note": ("Existing case: do not duplicate " "the gold dataset"),
            }
        )

    return queue


# =========================================================
# 6. 接收来自 Studio 的脱敏候选样本
# =========================================================


def collect_intake(path):

    queue = []

    if not path:
        return queue

    lines = Path(path).read_text(encoding="utf-8").splitlines()

    for line in lines:

        if not line.strip():
            continue

        r = json.loads(line)

        if r.get("deidentified_reviewed") is not True:

            raise ValueError("Candidate must pass privacy review first")

        required = (
            "source_ref",
            "task_type",
            "question_redacted",
        )

        if any(not isinstance(r.get(k), str) or not r[k].strip() for k in required):

            raise ValueError("Missing intake fields")

        queue.append(
            {
                **{k: r[k] for k in required},
                "origin": "studio_intake",
                "status": "UNLABELED",
            }
        )

    return queue


# =========================================================
# 7. 数据集冻结与指纹保存
# =========================================================


def write_json(path, data):

    content = (
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")

    Path(path).write_bytes(content)

    return sha(content)


def build(
    legacy_path,
    out,
    report_path=None,
    intake_path=None,
):

    raw = Path(legacy_path).read_bytes()

    legacy_hash = sha(raw)

    legacy = json.loads(raw)

    rows = migrate_legacy(legacy) + generate_slots()

    quality = audit(rows)

    if quality["errors"]:

        raise ValueError(quality["errors"])

    queue = []

    if report_path:

        queue += collect_badcases(
            load_json(report_path),
            legacy_hash,
            {c["id"] for c in legacy["cases"]},
        )

    queue += collect_intake(intake_path)

    out = Path(out)

    out.mkdir(
        parents=True,
        exist_ok=False,
    )

    hashes = {}

    # 平台全集保留尚未实现的用例
    hashes["platform.json"] = write_json(
        out / "platform.json",
        {
            "version": VERSION + "-platform",
            "cases": rows,
        },
    )

    for split in (
        "dev",
        "validation",
        "test",
        "regression",
    ):

        selected = [r for r in rows if r["split"] == split and r["gold_state"] in READY]

        name = split + ".json"

        hashes[name] = write_json(
            out / name,
            {
                "version": VERSION + "-" + split,
                "cases": selected,
            },
        )

    hashes["review_queue.json"] = write_json(
        out / "review_queue.json",
        queue,
    )

    manifest = {
        "version": VERSION,
        "seed": SEED,
        "legacy_sha256": legacy_hash,
        "audit": quality,
        "review_queue_count": len(queue),
        "artifacts": hashes,
    }

    write_json(
        out / "manifest.json",
        manifest,
    )

    return manifest


# =========================================================
# 8. 验证已冻结的数据集
# =========================================================


def verify(out):

    out = Path(out)

    m = load_json(out / "manifest.json")

    mismatches = [
        name
        for name, digest in m["artifacts"].items()
        if not (out / name).is_file() or sha((out / name).read_bytes()) != digest
    ]

    if mismatches:

        raise ValueError(f"Frozen artifact changed: {mismatches}")

    quality = audit(load_json(out / "platform.json")["cases"])

    if quality["errors"]:

        raise ValueError(quality["errors"])

    return quality


# =========================================================
# 9. 执行入口
# =========================================================


def main():

    parser = argparse.ArgumentParser()

    sub = parser.add_subparsers(
        dest="command",
        required=True,
    )

    b = sub.add_parser("build")

    b.add_argument("--legacy", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--report")
    b.add_argument("--intake")

    v = sub.add_parser("verify")

    v.add_argument("--out", required=True)

    args = parser.parse_args()

    result = (
        build(
            args.legacy,
            args.out,
            args.report,
            args.intake,
        )
        if args.command == "build"
        else verify(args.out)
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
