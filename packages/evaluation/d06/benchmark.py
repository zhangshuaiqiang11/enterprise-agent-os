"""Freeze case data. Keep the oracle out of the worker input."""
import json
import hashlib
from .infra import isolation, file_case, queue_case, query_case

OPS = {"S": isolation, "F": file_case, "Q": queue_case, "D": query_case}


def cases():
    rows = []
    def add(group, name, expected, critical=True):
        rows.append(dict(id=f"08-{group}-{name}", adapter="day06_infra",
                         input={"group":group, "scenario":name},
                         category=group, expected=expected,
                         critical=list(expected) if critical else []))
    for name in ("normal","privileged","host_mount","missing_seccomp","root"):
        add("S", name, {"admit":name=="normal"})
    for name in ("name","nested","absolute","valid","link"):
        add("F", name, {"admit": name in ("name","valid")})
    for name in ("owner","peer","foreign","revoked"):
        add("F", name, {"bytes_visible": name=="owner"})
    for name in ("upload","corrupt","bad_schema","gap","duplicate","reordered","empty",
                 "report","wrong_margin","missing_risk","wrong_source","unreadable"):
        add("F", name, {"accepted":name in ("upload","report")})
    for name, state, tries, epochs in [
        ("normal","done",1,[1]), ("compete","done",1,[1]), ("cancel","cancelled",1,[]),
        ("timeout","running",1,[]), ("reclaim","done",2,[2]), ("renew","done",1,[1]),
        ("redelivery","done",1,[1]), ("retry","done",2,[2]), ("dead","dead",3,[]),
        ("crash","running",1,[])]:
        add("Q",name,{"state":state,"tries":tries,"effects":epochs,"receipts":epochs,
                      "dead_letters":int(state=="dead")})
    add("D","readonly",{"write_blocked":True})
    for name, expected in {"count":[2],"sum":[240000],"list":[120000,120000],
                           "empty":[0],"average":[120000.0],"max":[120000]}.items():
        add("D",name,{"rows":expected})
    return rows


def fingerprint(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",",":"),
                                     allow_nan=False).encode()).hexdigest()


def validate(rows):
    seen = set()
    if not rows:
        raise ValueError("empty benchmark")
    for item in rows:
        key = item["id"]
        if not key or key in seen or not item["expected"] or not set(item["critical"]) <= item["expected"].keys():
            raise ValueError("invalid case or duplicate id")
        seen.add(key)


def worker(data, variant="candidate"):
    if variant not in ("candidate","baseline") or data not in [x["input"] for x in cases()]:
        raise ValueError("unregistered workload")
    return OPS[data["group"]](data["scenario"], variant=="candidate")
