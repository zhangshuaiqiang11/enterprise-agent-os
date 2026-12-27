"""Compare paired, frozen RAG reports without mixing development and holdout."""
import argparse
import json
import random
from pathlib import Path

METRICS = ("file_recall", "answer_match", "evidence_recall", "all_evidence", "answer_terms_all", "correct")


def percentile(values, p):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round((len(ordered) - 1) * p))]


def paired_interval(deltas, *, repeats=5000, seed=202608):
    if len(deltas) < 2:
        return None
    rng = random.Random(seed)
    means = [sum(rng.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(repeats)]
    return [round(percentile(means, .025), 4), round(percentile(means, .975), 4)]


def compare(before, after):
    for key in ("dataset_sha256", "corpus_sha256", "retrieval"):
        if before[key] != after[key]:
            raise ValueError(f"实验条件不同 {key}")
    def by_key(report):
        rows = {(r["group"], r["query"]): r for r in report["rows"]}
        if len(rows) != len(report["rows"]):
            raise ValueError("题目重复，无法逐题配对")
        return rows
    a, b = by_key(before), by_key(after)
    if a.keys() != b.keys():
        raise ValueError("两次题目不同")
    result = {}
    for group in ("development", "holdout"):
        pairs = [(a[k], b[k]) for k in a if k[0] == group]
        metrics = {}
        for metric in METRICS:
            values = [(float(x["scores"][metric]), float(y["scores"][metric]))
                      for x, y in pairs
                      if x["gold_source_valid"] is not False and y["gold_source_valid"] is not False
                      and x["scores"].get(metric) is not None and y["scores"].get(metric) is not None]
            if not values:
                continue
            delta = [y - x for x, y in values]
            metrics[metric] = {
                "n": len(values), "before": round(sum(x for x, _ in values) / len(values), 4),
                "after": round(sum(y for _, y in values) / len(values), 4),
                "delta": round(sum(delta) / len(delta), 4),
                "improved": sum(d > 0 for d in delta), "regressed": sum(d < 0 for d in delta),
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
