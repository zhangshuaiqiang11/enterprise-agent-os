"""Compare trusted observations against independent labels. Never return raw model text."""
from math import log2
from .engine import score


def retrieval(ids, grades, k):
    if type(k) is not int or k < 1 or any(type(x) is not int or x<0 or x>3 for x in grades.values()):
        raise ValueError("invalid qrels")
    gold = {key for key,v in grades.items() if v}
    top = ids[:k]
    if not gold:
        return {"empty_correct": not top}
    seen=set()
    gains=[]
    for key in top:
        gains.append(grades.get(key,0) if key not in seen else 0)
        seen.add(key)
    ranks = [i for i,v in enumerate(gains,1) if v]
    def dcg(gs):
        return sum((2**v-1)/log2(i+2) for i,v in enumerate(gs))
    return {"recall":len(ranks)/len(gold),"precision":len(ranks)/k,
            "hit":bool(ranks),"rr":1/ranks[0] if ranks else 0.,
            "ndcg":dcg(gains)/dcg(sorted(grades.values(),reverse=True)[:k])}


def check_trace(events):
    if not isinstance(events,list) or not events:
        return "UNOBSERVED"
    if any(not isinstance(e,dict) or type(e.get("seq")) is not int
           or not isinstance(e.get("kind"),str) or not e["kind"] for e in events):
        return "UNOBSERVED"
    seq = [e["seq"] for e in events]
    return "PASS" if all(b>a for a,b in zip(seq,seq[1:])) else "FAIL"


def grade(labels, obs):
    # Called only with server-collected measurements. Labels come from a frozen benchmark.
    result = {}
    metrics = {}
    def compare(day, name, expected, observed):
        result[day+" "+name] = score(expected, observed)
    def exact(day, name, fields):
        if any(k in labels for k in fields):
            expected = {k:labels[k] for k in fields if k in labels}
            compare(day,name,expected,obs)
    exact("03","模型与恢复",("model","schema_ok","resume_count","cache_hit","effects"))
    exact("04","授权与隔离",("decision","leaked_count","policy_version"))
    exact("05","意图与工具",("intent","slots","tool","args","tool_succeeded","result_used","skill"))
    if "qrels" in labels:
        if "retrieved" in obs:
            metrics = retrieval(obs["retrieved"],labels["qrels"],labels["k"])
            if "empty_correct" in metrics:
                compare("06","无答案召回",{"empty_correct":True},metrics)
            else:
                compare("06","召回",{"ok":True},{"ok":metrics["recall"]>=labels["min_recall"]})
        else:
            result["06 召回"]="UNOBSERVED"
    exact("06","生成与引用",("correct","supported","citation_ids"))
    if "deps" in labels:
        completed=set()
        started=set()
        active=set()
        ok=True
        events=obs.get("events")
        state=check_trace(events)
        if state=="PASS":
            for e in events:
                if e["kind"] not in {"task.start","task.end"}:
                    continue
                task=e.get("task")
                if task not in labels["deps"]:
                    ok=False
                    continue
                if e["kind"]=="task.start":
                    ok &= (set(labels["deps"][task])<=completed and task not in active
                           and task not in completed and e.get("agent") in labels["agents"][task])
                    started.add(task)
                    active.add(task)
                else:
                    ok &= task in active
                    active.discard(task)
                    if e.get("status")=="ok":
                        completed.add(task)
            state="FAIL" if not ok else "UNOBSERVED" if not started else (
                "PASS" if ok and not active and completed==set(labels["deps"]) else "FAIL")
        result["07 协作轨迹"]=state
    exact("07","交接与记忆",("handoff_valid","memory_ids","used_versions","context_leak_count"))
    exact("08","交付与审计",("artifact_ok","audit_count","effect_count","lineage_ok","job_state","row_scope_ok"))
    if not result:
        raise ValueError("no supported labels")
    return {"checks":result,"metrics":metrics,
            "status":"FAIL" if "FAIL" in result.values() else
                     "UNOBSERVED" if "UNOBSERVED" in result.values() else "PASS"}


def inspect_document(doc):
    if not isinstance(doc,dict):
        doc={}
    events=doc.get("events")
    facts = {}
    state = doc.get("state")
    if isinstance(state, dict):
        for key in ("job_status", "attempt", "all_verified", "retry_exhausted", "error_code"):
            value = state.get(key)
            if type(value) in (str, int, bool):
                facts[key] = value
    if isinstance(events, list) and check_trace(events) == "PASS":
        facts["job_started_count"] = sum(e["kind"] == "job.started" for e in events)
        facts["job_completed_count"] = sum(e["kind"] == "job.completed" for e in events)
        facts["cleanup_pending_count"] = sum(e["kind"] in ("job.cleanup.pending", "job.cleanup.verifying") for e in events)
        # Only derive operational telemetry from the actual event stream.
        if doc.get("mode") == "quote-analysis" and all("at" in e and "status" in e for e in events):
            from packages.quote_analysis.observation import observe_run
            stats = observe_run(events)
            for attempt in stats["attempts"][-1:]:
                evaluation = attempt.get("evaluation")
                if isinstance(evaluation, dict) and evaluation.get("version") == "quote-report-v1":
                    checks = evaluation.get("checks")
                    if isinstance(checks, dict) and checks and all(type(v) is bool for v in checks.values()):
                        facts["quote_report_selfcheck_passed"] = sum(checks.values())
                        facts["quote_report_selfcheck_total"] = len(checks)
            for key in ("submit_to_draft_ms", "draft_to_decision_ms"):
                if stats[key] is not None:
                    facts[key] = stats[key]
    return {"origin":"studio","score_state":"unlabeled","facts":facts,"event_count":len(events) if isinstance(events,list) else None,
            "ordering":check_trace(events),"release":"NOT_EVALUATED",
            "checks":{d:"UNOBSERVED" for d in ["03","04","05","06","07","08"]}}
