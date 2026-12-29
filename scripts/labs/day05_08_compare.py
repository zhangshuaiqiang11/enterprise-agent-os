"""Compare fixed-roster paired reports. Reject missing, invalid or incompatible scores."""
import argparse
import json
import math
import random
from pathlib import Path


def paired_interval(deltas, *, repeats=5000, seed=202608):
    # A degenerate empirical distribution does not establish equivalence.
    if len(set(deltas)) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(repeats))
    return [round(means[round((repeats - 1) * p)], 4) for p in (.025, .975)]


def _index(report):
    rows = {}
    for r in report["rows"]:
        group, expected = r["group"], r["expects_answer"]
        key = (group, r["query"], expected)
        if key in rows or type(expected) is not bool or r.get("gold_source_valid") is False:
            raise ValueError("重复题或无效标注")
        keys = {"refusal_recall"}
        if expected:
            keys = ({"file_recall", "answer_match"} if group == "development"
                    else {"evidence_recall", "all_evidence", "answer_terms_all"})
            keys.add("no_answer_rate")
        if set(r["scores"]) != keys:
            raise ValueError("评分项不完整")
        for name, v in r["scores"].items():
            if not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
                raise ValueError("非法得分")
            if name not in ("file_recall", "evidence_recall") and type(v) is not bool:
                raise ValueError("二元评分必须是布尔值")
        rows[key] = r["scores"]
    if not rows or len(rows) != len(report["roster"]) or set(rows) != set(map(tuple, report["roster"])):
        raise ValueError("题目与冻结清单不符")
    return rows


def compare(before, after):
    for key in ("dataset_sha256", "corpus_sha256", "pages_sha256", "retrieval", "embedding",
                "top_k", "grader", "roster"):
        if not before.get(key) or before[key] != after.get(key):
            raise ValueError(f"实验条件不同或缺失 {key}")
    a, b = _index(before), _index(after)
    result = {}
    for group in sorted({k[0] for k in a}):
        keys = [k for k in a if k[0] == group]
        metrics = {}
        for metric in sorted({m for k in keys for m in a[k]}):
            values = [(a[k][metric], b[k][metric]) for k in keys if metric in a[k]]
            delta = [y - x for x, y in values]
            direction = -1 if metric == "no_answer_rate" else 1
            metrics[metric] = {
                "n": len(values), "before": round(sum(x for x, _ in values) / len(values), 4),
                "after": round(sum(y for _, y in values) / len(values), 4),
                "delta": round(sum(delta) / len(delta), 4),
                "improved": sum(d * direction > 0 for d in delta),
                "regressed": sum(d * direction < 0 for d in delta),
                "paired_bootstrap_95": paired_interval(delta),
            }
        result[group] = metrics
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.before.read_text()), json.loads(args.after.read_text())),
                     ensure_ascii=False, indent=2))
