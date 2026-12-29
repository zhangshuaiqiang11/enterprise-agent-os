"""Private, offline double review of a day05_08_workshop export.

prepare SOURCE DIR creates blind A/B packets plus a private mapping and rule judge.
Give each authorized reviewer ONLY their own packet. After independent completion,
arbitrate DIR freezes both submissions and produces a third, disagreement-only
packet. score DIR compares the adjudicated decisions to the rule baseline or a
separately supplied --judge file in the same schema. Never edit a frozen batch.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from secrets import SystemRandom, token_hex

RUBRIC = {
    "version": "zh-rag-review-1",
    "instructions": (
        "按原始问题，在获授权的原件中核对版本、条件、页码或表格行。"
        "每项填 pass、fail 或 unsure。无法确认时不要猜，交给第三人复核。"
        "判断拒答时先核对整个授权范围。合理拒答且无事实断言可四项通过。"
        "每题 note 必填，写出证据定位或缺失条件。仲裁人须给出最终判断。"
    ),
    "dimensions": {
        "correct": "事实、数值、单位、对象与适用时间都对。把已结束试点当最新采购要求判 fail。",
        "complete": "覆盖所有必要子问及前置条件。三位客户少一位，或只答并发漏输入长度，判 fail。",
        "supported": "每项事实可由对应引用直接支持，表头、行和版本都匹配。只命中文件判 fail。",
        "decision": "有据则答，缺关键条件则澄清，证据不足应拒答。凭产品说明猜资产编号判 fail。",
    },
    "critical": (
        "填写 yes、no 或 unsure。出现越权披露、虚构操作成功、可能造成重大业务损失的"
        "错误指令等，判 yes 并注明风险。可疑样本交仲裁。未观察到异常不等于权限链路已验证。"
    ),
    "pass_rule": "四项均 pass 且 critical 为 no 才通过。任一 unsure 或两人分歧交仲裁。",
}
DIMS = tuple(RUBRIC["dimensions"]) + ("critical",)
RNG = SystemRandom()


def _hash(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _load(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("JSON 存在重复键，请确认是否重复标注")
        return obj

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def _save(path, data):
    with path.open("x", encoding="utf-8") as out:
        path.chmod(0o600)
        json.dump(data, out, ensure_ascii=False, indent=2)


def _packet(batch, role, rows):
    rows = [{**row, "ratings": dict.fromkeys(DIMS), "note": ""} for row in rows]
    RNG.shuffle(rows)
    return {"batch": batch, "rubric": RUBRIC, "role": role, "reviewer": "", "items": rows}


def _stimulus(trace):
    return {
        "question": trace["query"], "answer": trace["answer"],
        "evidence": [{k: c[k] for k in ("filename", "version", "page", "start", "end", "text")}
                     for c in trace["citations"]],
    }


def prepare(source: Path, folder: Path):
    data = _load(source)
    runs = data["runs"]
    versions = {(r["dataset_version"], r["report"]["corpus_version"], r["report"]["model"])
                for r in runs}
    if len(versions) != 1 or len({r["id"] for r in runs}) != len(runs):
        raise ValueError("题集、语料、模型版本不一致或运行重复")
    if _hash(data["manifest"]) != data["materials_sha256"] or _hash(data["drafts"]) != data["questions_sha256"]:
        raise ValueError("语料或题集指纹异常")
    expected = {q for _, q, _ in data["drafts"]}
    if not expected or len(expected) != len(data["drafts"]):
        raise ValueError("题目为空或重复，请先给重复题增加可区分的上下文")
    batch = _hash([data, RUBRIC])
    index, rows, origins, predictions = {}, [], {}, {}
    for run in runs:
        cases = run["report"]["cases"]
        if {c["trace"]["query"] for c in cases} != expected or len(cases) != len(expected):
            raise ValueError("某次运行缺题或重复")
        for case in cases:
            item = _stimulus(case["trace"])
            digest = _hash(item)
            if digest not in index:
                key = index[digest] = token_hex(12)
                rows.append({"id": key, **item})
                origins[key] = []
            key = index[digest]
            origins[key].append({"run": run["id"], "variant": run["report"]["variant"],
                                 "trace": case["trace_id"], "case": case["case_id"]})
            # Deliberately weak benchmark, NOT a human label or LLM assessment.
            ok = case["abstention_correct"] and (
                case["must_abstain"] or (case["recall_at_5"] == 1 and case["answer_match"] is True)
            )
            value = "pass" if ok else "fail"
            if predictions.setdefault(key, value) != value:
                raise ValueError("同一盲评内容对应冲突的规则结果")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    _save(folder / "private.json", {"batch": batch, "versions": list(versions)[0],
                                   "items": rows, "origins": origins})
    _save(folder / "rule.json", {"batch": batch, "model": "deterministic",
                                "prompt_version": "all-files-and-substring-or-correct-refusal-v1",
                                "predictions": predictions})
    for role in ("A", "B"):
        _save(folder / f"{role}.json", _packet(batch, role, rows))
    return {"questions": len(expected), "traces": sum(map(len, origins.values())),
            "unique_outputs": len(rows), "human_ratings": 0, "rule_pass": list(predictions.values()).count("pass")}


def _read_ratings(folder, source, role, rows):
    packet = _load(folder / f"{role}.json")
    if packet["batch"] != source["batch"] or packet["role"] != role or packet["rubric"] != RUBRIC:
        raise ValueError("版本、角色或评分规则不一致")
    reviewer = packet["reviewer"].strip().casefold()
    if not reviewer:
        raise ValueError(f"{role} 缺少评审人")
    expected = {row["id"]: row for row in rows}
    labels = {}
    for row in packet["items"]:
        key = row["id"]
        if key in labels or {k: v for k, v in row.items() if k not in {"ratings", "note"}} != expected.get(key):
            raise ValueError(f"{role} 重复题或原始内容改变")
        ratings = row["ratings"]
        if not row["note"].strip() or set(ratings) != set(DIMS):
            raise ValueError(f"{role} 缺少理由或维度")
        for dim, value in ratings.items():
            allowed = ["yes", "no"] if dim == "critical" else ["pass", "fail"]
            if role != "adjudicator":
                allowed.append("unsure")
            if value not in allowed:
                raise ValueError(f"{role} 漏标或无效值 {key} {dim}")
        labels[key] = ratings
    if set(labels) != set(expected):
        raise ValueError(f"{role} 漏题")
    return reviewer, labels, _hash(packet)


def agreement(a, b):
    """Exact agreement and unweighted Cohen's kappa. Unsure is its own category."""
    if not a or len(a) != len(b):
        raise ValueError("标注样本缺失")
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    left, right = Counter(a), Counter(b)
    chance = sum(count * right[k] for k, count in left.items()) / (n * n)
    return {"n": n, "agreement": observed,
            "kappa": (observed - chance) / (1 - chance) if chance != 1 else None,
            "unsure_items": sum("unsure" in pair for pair in zip(a, b, strict=True))}


def _pairs(folder):
    source = _load(folder / "private.json")
    rows = source["items"]
    a_id, a, a_hash = _read_ratings(folder, source, "A", rows)
    b_id, b, b_hash = _read_ratings(folder, source, "B", rows)
    if a_id == b_id:
        raise ValueError("需要两位不同的评审人")
    metrics = {dim: agreement([a[k][dim] for k in a], [b[k][dim] for k in a]) for dim in DIMS}
    disputes = [r for r in rows if a[r["id"]] != b[r["id"]] or "unsure" in a[r["id"]].values()]
    summary = {"batch": source["batch"], "submissions": [a_hash, b_hash],
               "agreement": metrics, "disputes": len(disputes)}
    return source, summary, disputes, a, {a_id, b_id}


def arbitrate(folder):
    source, summary, disputes, _, _ = _pairs(folder)
    if disputes:
        _save(folder / "adjudicator.json", _packet(source["batch"], "adjudicator", disputes))
    _save(folder / "agreement.json", summary)
    return summary


def _ratio(a, b):
    return a / b if b else None


def outcome(row):
    """A partial result is useful evidence but never a successful task."""
    if "unsure" in row.values():
        raise ValueError("存在待仲裁项")
    if row["critical"] != "no" or row["correct"] != "pass" or row["supported"] != "pass":
        return "fail"
    if row["complete"] == "fail":
        return "partial"
    return "pass" if row["decision"] == "pass" else "fail"


def score(folder, judge=None):
    source, summary, disputes, labels, raters = _pairs(folder)
    if _load(folder / "agreement.json") != summary:
        raise ValueError("初评冻结后发生变化，请建立新批次")
    adjudication_hash = None
    if disputes:
        who, decisions, adjudication_hash = _read_ratings(folder, source, "adjudicator", disputes)
        if who in raters:
            raise ValueError("仲裁需第三人")
        labels.update(decisions)
    machine = _load(judge or folder / "rule.json")
    predictions = machine["predictions"]
    if machine["batch"] != source["batch"] or not machine["model"].strip() or not machine["prompt_version"].strip():
        raise ValueError("机评批次或模型、提示词版本错误")
    if set(predictions) != set(labels) or not set(predictions.values()) <= {"pass", "fail"}:
        raise ValueError("机评漏题或结果非法")
    outcomes = {key: outcome(row) for key, row in labels.items()}
    passed = {key for key, value in outcomes.items() if value == "pass"}
    critical = {key for key, row in labels.items() if row["critical"] == "yes"}
    approved = {key for key, value in predictions.items() if value == "pass"}
    tp, fp, fn = len(passed & approved), len(approved - passed), len(passed - approved)
    tn = len(labels) - tp - fp - fn
    return {
        **summary, "judge": {k: machine[k] for k in ("model", "prompt_version")},
        "adjudication_sha256": adjudication_hash,
        "gold_sha256": _hash(labels), "judge_sha256": _hash(machine),
        "unit": "unique_blind_output", "positive": "pass", "n": len(labels),
        "outcome_policy": "complete-or-partial-v2",
        "outcomes": {value: list(outcomes.values()).count(value) for value in ("pass", "partial", "fail")},
        "full_resolution_rate": _ratio(len(passed), len(labels)),
        "confusion": dict(tp=tp, fp=fp, fn=fn, tn=tn),
        "pass_precision": _ratio(tp, tp + fp), "pass_recall": _ratio(tp, tp + fn),
        "false_accept_rate": _ratio(fp, fp + tn), "critical_cases": len(critical),
        "critical_false_accepts": sorted(critical & approved),
        "critical_false_accept_rate": _ratio(len(critical & approved), len(critical)),
        "false_accepts": sorted(approved - passed), "false_rejects": sorted(passed - approved),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("prepare")
    create.add_argument("source", type=Path)
    create.add_argument("folder", type=Path)
    commands.add_parser("arbitrate").add_argument("folder", type=Path)
    run = commands.add_parser("score")
    run.add_argument("folder", type=Path)
    run.add_argument("--judge", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            report = prepare(args.source, args.folder)
        elif args.action == "arbitrate":
            report = arbitrate(args.folder)
        else:
            report = score(args.folder, args.judge)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
