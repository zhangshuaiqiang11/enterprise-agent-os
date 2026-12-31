"""Versioned paired evaluation. Reference results cannot authorize deployment."""
import argparse
import json
from collections import Counter
from time import perf_counter_ns
from uuid import uuid4
from .benchmark import cases, validate, fingerprint, worker

VERSION = "day06.v1"


def score(expected, actual):
    if not isinstance(actual, dict) or any(k not in actual for k in expected):
        return "UNOBSERVED"
    return "PASS" if fingerprint(expected)==fingerprint({k:actual[k] for k in expected}) else "FAIL"


def evaluate(variant, dataset=None):
    dataset = cases() if dataset is None else dataset
    validate(dataset)
    if variant not in {"baseline", "candidate"}:
        raise ValueError("unknown variant")
    results = []
    for case in dataset:
        start = perf_counter_ns()
        try:
            observed = worker(dict(case["input"]), variant)
            status = score(case["expected"], observed)
        except Exception as error:
            observed, status = {"error_type":type(error).__name__}, "ERROR"
        results.append({"id":case["id"], "trace_id":uuid4().hex,
                        "elapsed_us":(perf_counter_ns()-start)//1000, "status":status,
                        "actual":observed, "expected":case["expected"],"group":case["category"]})
    return {"version":VERSION,"variant":variant,"run_id":uuid4().hex,
            "origin":"reference","dataset":fingerprint(dataset),"results":results,
            "counts":dict(Counter(r["status"] for r in results)),
            "release":"NOT_EVALUATED"}


def compare(a,b):
    for k in ("version","dataset","origin"):
        if a[k]!=b[k]:
            raise ValueError("incompatible "+k)
    def index(run):
        pairs = {r["id"]:r["status"] for r in run["results"]}
        if len(pairs)!=len(run["results"]) or not pairs:
            raise ValueError("incomplete run")
        return pairs
    first,second = index(a),index(b)
    if first.keys()!=second.keys():
        raise ValueError("different cases")
    return {key:first[key]+"->"+second[key] for key in first}


def pair():
    a,b = evaluate("baseline"),evaluate("candidate")
    changes = compare(a,b)
    return {"baseline":a, "candidate":b,"changes":changes,
            "regressions":[key for key,v in changes.items() if v.startswith("PASS->") and v!="PASS->PASS"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", action="store_true")
    parser.add_argument("--out")
    args = parser.parse_args()
    report = cases() if args.dataset else pair()
    body = json.dumps(report,ensure_ascii=False,indent=2)
    if args.out:
        with open(args.out,"x",encoding="utf-8") as stream:
            stream.write(body+"\n")
    else:
        print(body)
    if not args.dataset:
        for key in ("baseline","candidate"):
            print(key,report[key]["counts"],file=__import__("sys").stderr)
        if any(r["status"]!="PASS" for r in report["candidate"]["results"]):
            raise SystemExit(2)
