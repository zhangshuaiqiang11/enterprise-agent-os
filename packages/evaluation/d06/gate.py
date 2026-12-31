"""CI check over frozen scenarios + independent server observations, never over demo scores."""
import argparse
import json
import sys
from pathlib import Path
from .engine import VERSION, fingerprint
from .observations import grade

REQUIRED = {
    "03":{"model","schema_ok","resume_count","effects"},
    "04":{"decision","leaked_count","policy_version"},
    "05":{"intent","tool","args","result_used"},
    "06":{"qrels","k","min_recall","supported","correct","citation_ids"},
    "07":{"deps","agents","handoff_valid","context_leak_count","used_versions"},
    "08":{"artifact_ok","lineage_ok","effect_count","audit_count","job_state","row_scope_ok"},
}


def indexed(rows):
    index={r["id"]:r for r in rows}
    if not index or len(index)!=len(rows) or not all(type(k) is str and k for k in index):
        raise ValueError("empty benchmark or ambiguous case id")
    return index


def check(frozen, actual, pinned):
    if fingerprint(frozen)!=pinned or actual["dataset"]!=pinned or actual["grader"]!=VERSION:
        raise ValueError("benchmark or grader changed")
    if actual["origin"]!="project" or not actual["target"]:
        raise ValueError("project evidence required")
    cases=indexed(frozen)
    observations=indexed(actual["runs"])
    if observations.keys()-cases.keys():
        raise ValueError("unexpected observations")
    covered=set()
    output=[]
    traces=set()
    for key,case in cases.items():
        lesson=case["day"]
        labels=case["labels"]
        if not REQUIRED[lesson]<=labels.keys():
            raise ValueError("incomplete labels for "+lesson)
        if any(labels[k] is None for k in REQUIRED[lesson]):
            raise ValueError("null labels")
        if lesson=="07" and (not labels["deps"] or labels["deps"].keys()!=labels["agents"].keys()):
            raise ValueError("invalid dependencies")
        if lesson=="06" and not 0<=labels["min_recall"]<=1:
            raise ValueError("invalid recall floor")
        covered.add(lesson)
        run=observations.get(key)
        row={"id":key,"day":lesson,"status":"UNOBSERVED"}
        if run:
            trace=run.get("trace_id")
            if not trace or trace in traces:
                raise ValueError("missing or duplicate trace")
            traces.add(trace)
            if run.get("error"):
                row["status"]="ERROR"
            else:
                row.update(grade(labels,run["observed"]))
        output.append(row)
    missing=sorted(set(REQUIRED)-covered)
    return {"dataset":pinned,"target":actual["target"],"missing_days":missing,
            "gate":"BLOCK" if missing or any(r["status"]!="PASS" for r in output) else "PASS",
            "cases":output}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("dataset",type=Path)
    parser.add_argument("observations",type=Path)
    parser.add_argument("--pinned",required=True)
    args=parser.parse_args()
    try:
        result=check(json.loads(args.dataset.read_text()),json.loads(args.observations.read_text()),args.pinned)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        sys.exit(0 if result["gate"]=="PASS" else 2)
    except (ValueError,KeyError,OSError,TypeError) as err:
        print("BLOCK: invalid inputs",type(err).__name__,file=sys.stderr)
        sys.exit(2)
