import argparse
import hashlib
import json
import math
import time
import sys

if __name__ == "__main__":
    sys.modules.setdefault("packages.evaluation.engine", sys.modules[__name__])

from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

EVALUATOR_VERSION = "0.2.1"


class NotRun(RuntimeError):
    """An explicitly disabled evaluation dependency."""

STATUSES = (
    "PASS",
    "FAIL",
    "ERROR",
    "NOT_RUN",
)


# =========================================================
# 1. 加载评测集与计算版本指纹
# =========================================================


def read_dataset(path):

    raw = Path(path).read_bytes()

    data = json.loads(raw)

    # 兼容课件生成的裸列表格式，缺少版本号时用文件名代替
    if isinstance(data, list):

        data = {"cases": data}

    data.setdefault("version", Path(path).stem)

    cases = data["cases"]

    ids = [case["id"] for case in cases]

    if not ids or len(set(ids)) != len(ids):

        raise ValueError("Dataset empty or duplicate case IDs")

    for case in cases:

        if not case["expected"]:

            raise ValueError(f"Empty expected: {case['id']}")

        if not set(case.get("critical", [])) <= set(case["expected"]):

            raise ValueError(f"Invalid critical fields: {case['id']}")

    digest = hashlib.sha256(raw).hexdigest()

    return data, digest


# =========================================================
# 2. 确定性评分规则
# =========================================================


def equivalent(actual, expected):

    # 保证 true 与 1 不会被错误地判断为相同

    return json.dumps(
        actual,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ) == json.dumps(
        expected,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )


# =========================================================
# 3. 执行单条评测
# =========================================================


def evaluate(case, adapters):

    result = {
        "case_id": case["id"],
        "adapter": case["adapter"],
        # 兼容只写 category 或没有分类的用例
        "scenario": case.get("scenario") or case.get("category") or "uncategorized",
        "origin": case.get("origin", "legacy_fixture_or_live"),
        "eval_run_id": str(uuid4()),
        "checks": [{"field": k, "critical": k in case.get("critical", []),
                    "expected": v, "status": "UNOBSERVED"} for k, v in case["expected"].items()],
    }

    adapter = adapters.get(case["adapter"])

    if adapter is None:

        return {
            **result,
            "status": "NOT_RUN",
            "reason": "adapter_not_registered",
        }

    started = time.perf_counter()

    try:

        # 只传入 input，禁止被测模块读取黄金标签
        actual = adapter(deepcopy(case["input"]))
        if case.get("grader") == "rag_v1":
            from packages.evaluation.rag_adapters import (
                grade_rag,
            )

            actual = grade_rag(
                case,
                actual,
            )
        elif case.get("grader") == "rag_project_v1":

            from packages.evaluation.rag_adapters import (
                grade_project_retrieval,
            )

            actual = grade_project_retrieval(
                case,
                actual,
            )
        if not isinstance(actual, dict):

            raise TypeError("Adapter must return a dict")

        json.dumps(
            actual,
            ensure_ascii=False,
            allow_nan=False,
        )

    except Exception as exc:

        return {
            **result,
            "status": "NOT_RUN" if isinstance(exc, NotRun) else "ERROR",
            "reason": type(exc).__name__,
            "latency_ms": round(
                (time.perf_counter() - started) * 1000,
                3,
            ),
        }

    result["latency_ms"] = round(
        (time.perf_counter() - started) * 1000,
        3,
    )

    # 后续接入真实 Trace 时保留其 ID
    if isinstance(actual.get("trace_id"), str):

        result["trace_id"] = actual["trace_id"]

    if isinstance(actual.get("telemetry"), dict):

        result["telemetry"] = actual["telemetry"]

    # The relevance labels remain outside adapter input. Metrics are derived by
    # the evaluator from actual ranked IDs, including separate no-answer cases.
    if "retrieval_qrels" in case:
        from packages.evaluation.d06.observations import retrieval
        try:
            ids = actual["retrieved"]
            if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
                raise ValueError("invalid retrieved IDs")
            result["retrieval_metrics"] = retrieval(ids, case["retrieval_qrels"], case["retrieval_k"])
        except (KeyError, TypeError, ValueError) as exc:
            result.update(status="ERROR", reason=type(exc).__name__)
            return result

    result["checks"] = []
    for key, expected in case["expected"].items():

        observed = key in actual

        check = {
            "field": key,
            "critical": key in case.get("critical", []),
            "expected": expected,
        }

        if not observed:

            check["status"] = "UNOBSERVED"

        else:

            check["actual"] = actual[key]

            check["status"] = "PASS" if equivalent(actual[key], expected) else "FAIL"

        result["checks"].append(check)

    check_statuses = {check["status"] for check in result["checks"]}

    result["status"] = (
        "ERROR"
        if "UNOBSERVED" in check_statuses
        else "FAIL" if "FAIL" in check_statuses else "PASS"
    )

    return result


# =========================================================
# 4. 汇总指标
# =========================================================


def summarize(rows):

    counts = Counter(row["status"] for row in rows)

    metrics = defaultdict(Counter)

    critical_violations = 0

    for row in rows:

        for check in row["checks"]:

            key = f"{row['adapter']}." f"{check['field']}"

            metrics[key][check["status"]] += 1

            critical_violations += int(check["critical"] and check["status"] != "PASS")

    total = len(rows)

    graded = counts["PASS"] + counts["FAIL"]

    coverage = graded / total if total else 0

    success = counts["PASS"] / graded if graded else None

    latencies = sorted(row["latency_ms"] for row in rows if "latency_ms" in row)

    p95 = latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None

    retrieval_rows = [row["retrieval_metrics"] for row in rows if "retrieval_metrics" in row]
    answerable = [r for r in retrieval_rows if "recall" in r]
    no_answer = [r for r in retrieval_rows if "empty_correct" in r]
    ranking = {key: sum(r[key] for r in answerable) / len(answerable)
               for key in ("recall", "precision", "hit", "rr", "ndcg")} if answerable else {}
    return {
        "retrieval_summary": {"answerable": len(answerable), "no_answer": len(no_answer),
                              "macro": ranking,
                              "no_answer_accuracy": sum(r["empty_correct"] for r in no_answer) / len(no_answer) if no_answer else None},
        "total": total,
        "counts": {status: counts[status] for status in STATUSES},
        "gradable_coverage": coverage,
        "strict_pass_rate": success,
        "critical_check_violations": critical_violations,
        "critical_unobserved": sum(c["critical"] and c["status"] == "UNOBSERVED" for r in rows for c in r["checks"]),
        "all_case_pass_rate": counts["PASS"] / total if total else None,
        "latency_p95_ms": p95,
        "metrics": {key: dict(value) for key, value in sorted(metrics.items())},
        # 本课采用严格的实验验收门槛
        "gate": ("PASS" if total and counts["PASS"] == total else "BLOCKED"),
    }


# =========================================================
# 5. 批量执行评测实验
# =========================================================


def run_suite(
    dataset,
    dataset_hash,
    adapters,
    scope,
    target_version="working-tree",
):

    cases = [
        case for case in dataset["cases"] if scope == "all" or case["adapter"] == scope
    ]

    if not cases:

        raise ValueError("No cases in selected scope")

    rows = [evaluate(case, adapters) for case in cases]

    return {
        "experiment_id": str(uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset_version": dataset["version"],
        "dataset_sha256": dataset_hash,
        "evaluator_version": EVALUATOR_VERSION,
        "scope": scope,
        "target_version": target_version,
        "summary": summarize(rows),
        "rows": rows,
    }


# =========================================================
# 6. 基线与候选版本对比
# =========================================================


def compare(before, after):

    # 数据集、评分引擎版本及测试范围必须一致
    for key in (
        "dataset_sha256",
        "evaluator_version",
        "scope",
    ):

        if before[key] != after[key]:

            raise ValueError(f"Incompatible experiments: {key}")

    old = {row["case_id"]: row["status"] for row in before["rows"]}

    new = {row["case_id"]: row["status"] for row in after["rows"]}

    if old.keys() != new.keys():

        raise ValueError("Case IDs changed")

    return {
        "fixed": [key for key in old if old[key] == "FAIL" and new[key] == "PASS"],
        "regressed": [key for key in old if old[key] == "PASS" and new[key] != "PASS"],
        "other_transitions": [
            [key, old[key], new[key]]
            for key in old
            if old[key] != new[key]
            and old[key] != "PASS"
            and not (old[key] == "FAIL" and new[key] == "PASS")
        ],
    }


# =========================================================
# 7. 实验入口
# =========================================================


def main():

    from packages.evaluation.adapters import ADAPTERS

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--dataset",
        default=("packages/evaluation/datasets/" "day06_v0.1.json"),
    )

    parser.add_argument(
        "--adapter",
        default="all",
    )

    parser.add_argument(
        "--out",
        required=True,
    )

    parser.add_argument(
        "--target-version",
        required=True,
    )

    parser.add_argument(
        "--compare",
    )

    args = parser.parse_args()

    dataset, digest = read_dataset(args.dataset)

    report = run_suite(
        dataset,
        digest,
        ADAPTERS,
        args.adapter,
        args.target_version,
    )

    if args.compare:

        baseline = json.loads(Path(args.compare).read_text(encoding="utf-8"))

        report["comparison"] = compare(
            baseline,
            report,
        )

    out = Path(args.out)

    out.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    if out.exists():

        raise FileExistsError(f"Refusing to replace report: {out}")

    out.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    for row in report["rows"]:

        bad = [check["field"] for check in row["checks"] if check["status"] != "PASS"]

        print(
            row["status"],
            row["case_id"],
            ",".join(bad) or row.get("reason", "-"),
        )

    print(
        json.dumps(
            report["summary"],
            ensure_ascii=False,
            indent=2,
        )
    )

    if "comparison" in report:

        print(
            "comparison:",
            report["comparison"],
        )

    print("report:", out)

    return 0 if report["summary"]["gate"] == "PASS" else 2


if __name__ == "__main__":

    raise SystemExit(main())
