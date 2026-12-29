"""Produce a text-free diagnostic report. A clean machine run still needs human review."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path

from scripts.labs.day05_08_compare import compare


def latency(rows, key):
    times = sorted(row["metrics"][key] for row in rows)
    return {f"p{q}": times[math.ceil(len(times) * q / 100) - 1] for q in (50, 95)}


def suspect(scores):
    if scores.get("refusal_recall") is False:
        return "missed_abstention"
    if scores.get("no_answer_rate"):
        return "answerable_without_citations"
    if scores.get("file_recall", 1) < 1:
        return "missing_document"
    if scores.get("all_evidence") is False:
        return "missing_evidence_anchor"
    if scores.get("answer_terms_all") is False or scores.get("answer_match") is False:
        return "inspect_extraction_or_grader"
    return None


def summarize(report):
    rows = report["rows"]
    return {
        "requests": len(rows),
        "latency_ms": {name: latency(rows, name) for name in ("plan_ms", "retrieval_ms", "total_ms")},
        "stop_reasons": dict(Counter(x["metrics"]["stop_reason"] for x in rows)),
        "routes": dict(Counter(x["plan"]["route"] for x in rows)),
        "graph_calls": sum(x["metrics"]["graph_calls"] for x in rows),
        "review_queue": [{"group": x["group"], "trace": x["trace"], "reason": reason}
                         for x in rows if (reason := suspect(x["scores"]))],
    }


def diagnose(control, candidate):
    result = compare(control, candidate)
    reasons = [f"{group}.{metric}.regressed" for group, metrics in result.items()
               for metric, change in metrics.items() if change["regressed"]]
    fresh = result.get("holdout", {})
    if not fresh or not {"refusal_recall", "all_evidence"} <= fresh.keys():
        reasons.append("no_new_positive_and_negative_cases")
    else:
        if fresh["refusal_recall"]["after"] < 1:
            reasons.append("missed_abstention_on_holdout")
        if fresh["all_evidence"]["after"] == 0 or fresh["answer_terms_all"]["after"] == 0:
            reasons.append("no_successful_answer_on_holdout")
    return {"dataset": candidate["dataset_sha256"], "control": summarize(control),
            "candidate": summarize(candidate), "scores": result,
            "decision": "hold" if reasons else "requires_human_review", "blockers": reasons}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--gate", action="store_true", help="有回退、缺新题或漏拒时以非零退出")
    args = parser.parse_args()
    output = diagnose(json.loads(args.control.read_text()), json.loads(args.candidate.read_text()))
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if args.gate and output["decision"] == "hold":
        raise SystemExit(1)
