"""Conservative release recommendations from recorded version comparisons."""
import hashlib
import os
import math


def case_key(text):
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()


def minimum_cases():
    try:
        return max(3, min(100, int(os.getenv("AGENT_GATE_MIN_CASES", "3"))))
    except ValueError:
        return 3


def evaluate_gate(records, version, minimum=None):
    """Count distinct inputs, require successful assertions and no paired regression."""
    minimum = minimum or minimum_cases()
    cases = {}
    for record in records:  # newest first
        data = record.data
        key = data.get("case_key")
        if not key or key in cases:
            continue
        rows = data.get("rows", [])
        candidate = next((r for r in rows if r.get("version") == version), None)
        if not candidate:
            continue
        cases[key] = (candidate, [r for r in rows if r.get("version") != version])
    reasons = []
    if len(cases) < minimum:
        reasons.append(f"需要至少 {minimum} 个不同输入，当前 {len(cases)} 个")
    failures = regressions = unpaired = 0
    for candidate, others in cases.values():
        c = candidate.get("checks") or {}
        total = c.get("total", 0)
        if candidate.get("status") != "completed" or not total or c.get("matched", 0) != total:
            failures += 1
        baselines = [r for r in others if r.get("status") == "completed" and
                     (r.get("checks") or {}).get("total", 0) > 0]
        if not baselines:
            unpaired += 1
        for baseline in baselines:
            b = baseline["checks"]
            if total and c.get("matched", 0) * b["total"] < b.get("matched", 0) * total:
                regressions += 1
                break
    if failures:
        reasons.append(f"{failures} 个输入未完成或断言未通过")
    if regressions:
        reasons.append(f"{regressions} 个输入低于对照版本")
    if unpaired:
        reasons.append(f"{unpaired} 个输入缺少有效对照")
    return {"passed": not reasons, "cases": len(cases), "minimum": minimum,
            "failures": failures, "regressions": regressions, "reasons": reasons}


def recommend_models(records):
    """Recommend only fully passing models on the same measured inputs."""
    samples = {}
    for record in records:
        key = record.data.get("case_key")
        if not key:
            continue
        for row in record.data.get("rows", []):
            model = row.get("model")
            if model and (key, model) not in samples:
                samples[key, model] = row
    models = sorted({model for _, model in samples})
    common = sorted({key for key, _ in samples if all((key, m) in samples for m in models)})
    if len(models) < 2 or len(common) < minimum_cases():
        return {"ready":False, "reason":"需要至少两个模型在相同的三个以上输入上的对照证据"}
    ranked = []
    for model in models:
        rows = [samples[key, model] for key in common]
        if any(r.get("status") != "completed" or not (r.get("checks") or {}).get("total")
               or r["checks"]["matched"] != r["checks"]["total"]
               or type(r.get("actual_micro_usd")) is not int for r in rows):
            continue
        times = sorted(r["elapsed_ms"] for r in rows)
        ranked.append({"model":model, "cases":len(rows),
                       "mean_micro_usd":round(sum(r["actual_micro_usd"] for r in rows)/len(rows)),
                       "p95_ms":times[math.ceil(len(times)*.95)-1]})
    ranked.sort(key=lambda r: (r["mean_micro_usd"], r["p95_ms"], r["model"]))
    return {"ready":bool(ranked), "ranking":ranked, "cases":len(common),
            "reason":"仅供审核，模型路由配置保持不变" if ranked else "缺少全部通过且有实际费用的模型"}
