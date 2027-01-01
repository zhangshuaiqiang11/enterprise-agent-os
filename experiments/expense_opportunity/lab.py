#!/usr/bin/env python3
"""A synthetic, offline expense-triage experiment. No production connections."""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

LABELS = ("standard_review", "missing_material", "exception_review", "duplicate_review", "manual_review")
TEXT_LABELS = ("standard_review", "missing_material", "exception_review", "manual_review")
DEPARTMENTS = ("HR", "IT", "销售")
SIZES = {"train": 400, "dev": 120, "test": 200, "restricted": 40, "other_tenant": 80}

# Different document wording families are reserved for each split.
NOTES = {
    "train": {
        "standard_review": ["发票已附，行程与原计划一致。", "票据随单提交，未发生行程调整。", "按原计划出差，报销凭证均已附上。"],
        "missing_material": ["发票尚未开具，收到后补交。", "报销附件中缺少住宿发票，正在索取。", "电子票据还没收到，暂时无法提供。"],
        "exception_review": ["临时改签未取得事前特批，请核实例外审批。", "行程变更未获预先批准，需走例外审核。", "未办事前改签审批，需财务核实。"],
        "manual_review": ["票据和行程情况请向经办人确认。", "附件状态尚未核实，请联系申请人。", "情况待补充说明，目前无法判断。"],
    },
    "dev": {
        "standard_review": ["本次出差按批准行程执行，报销票据已经提交。", "没有临时调整，所需发票已一并递交。"],
        "missing_material": ["酒店还未寄来发票，需等票到再补。", "交通费票据目前无法提供，申请人正在补办。"],
        "exception_review": ["临时更改车次前未申请特批，需要例外复核。", "变更行程没有预先批准的记录，需核实例外。"],
        "manual_review": ["是否调整行程及票据是否齐全，暂未确认。", "请先联系经办人核对，现有说明不完整。"],
    },

    "test": {
        "standard_review": ["此前票据问题已解决，本次发票已附，行程未变。", "经办人确认按原批准计划出行，票据已交。", "本次行程如原计划，所需凭证均已递交。"],
        "missing_material": ["住宿方还没开票，现阶段无法附上发票。", "车票凭证未收到，待补齐后再交财务。", "申请附件缺少交通发票，正在联系补办。"],
        "exception_review": ["出行前临时换了车次，没有取得事前特批。", "行程发生调整，未拿到预先授权，需核实例外。", "改签前未获得批准，请按例外情形审核。"],
        "manual_review": ["发票和改签授权情况均待核实。", "现有附件不完整，是否需要特批尚不清楚。", "请联系经办人补充情况，当前无法确认凭证状态。"],
    },
}


def features(text: str) -> Counter[str]:
    """Character n-grams, with document IDs and metadata excluded."""
    clean = "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text.lower()))
    return Counter(clean[i:i+n] for n in (2, 3, 4) for i in range(len(clean)-n+1))


class TextModel:
    """Multinomial Naive Bayes, trained only on the training partition."""

    def __init__(self, examples: list[tuple[str, str]]):
        self.docs = Counter()
        self.counts = {label: Counter() for label in TEXT_LABELS}
        self.vocabulary = set()
        for text, label in examples:
            if label not in self.counts:
                raise ValueError("Unexpected training label")
            grams = features(text)
            self.docs[label] += 1
            self.counts[label].update(grams)
            self.vocabulary.update(grams)
        if any(not self.docs[label] for label in TEXT_LABELS):
            raise ValueError("All text classes need training examples")
        self.totals = {label: sum(self.counts[label].values()) for label in TEXT_LABELS}

    def predict(self, text: str, margin: float) -> str:
        grams = features(text)
        known = {g: n for g, n in grams.items() if g in self.vocabulary}
        if not known:
            return "manual_review"
        alpha = 0.5
        total_docs = sum(self.docs.values())
        scores = []
        for label in TEXT_LABELS:
            denominator = self.totals[label] + alpha * len(self.vocabulary)
            score = math.log(self.docs[label] / total_docs)
            score += sum(n * math.log((self.counts[label][g] + alpha) / denominator)
                         for g, n in known.items())
            scores.append((score, label))
        scores.sort(reverse=True)
        return scores[0][1] if scores[0][0] - scores[1][0] >= margin else "manual_review"


def make_data(seed: int) -> tuple[list[dict], list[dict], list[dict]]:
    rng = random.Random(seed)
    cases = []
    for split, size in SIZES.items():
        wording_split = split if split in NOTES else "test"
        for _ in range(size):
            is_text = rng.random() < 0.55
            label = rng.choice(TEXT_LABELS if is_text else LABELS)
            tenant = "other" if split == "other_tenant" else "demo"
            department = "法务" if split == "restricted" else rng.choice(DEPARTMENTS)
            start, days = ((date(2026, 1, 1), 120) if split == "train" else
                           (date(2026, 5, 1), 61) if split == "dev" else
                           (date(2026, 7, 1), 184))
            submitted = (start + timedelta(days=rng.randrange(days))).isoformat()
            version = "v1" if submitted < "2026-07-01" else "v2"
            cap = 60000 if version == "v1" else 80000
            amount = rng.randint(3000, cap - 1000)
            receipt, change, approval, duplicate = "verified", "no", "unknown", 0
            note = "差旅费用报销申请。"
            if is_text:
                receipt, change, approval = "unknown", "unknown", "unknown"
                note = rng.choice(NOTES[wording_split][label])
            elif label == "missing_material":
                receipt = "missing"
            elif label == "exception_review":
                change, approval = "yes", "unapproved"
            elif label == "duplicate_review":
                duplicate = 1
            elif label == "manual_review":
                receipt = "unknown"
            elif label == "standard_review" and rng.random() < 0.35:
                # An over-limit claim with verified prior approval can enter standard review.
                amount, change, approval = cap + rng.randint(100, 20000), "yes", "approved"
            cases.append(dict(split=split, label=label, tenant=tenant, department=department,
                              submitted=submitted, policy_version=version, amount_cents=amount,
                              duplicate=duplicate, receipt=receipt, change_state=change,
                              approval=approval, note=note))
    rng.shuffle(cases)
    for index, case in enumerate(cases, 1):
        case["case_id"] = f"E{index:06d}"
    policies = [
        dict(tenant=tenant, version=version, valid_from=start, valid_to=end, cap_cents=cap)
        for tenant in ("demo", "other")
        for version, start, end, cap in (
            ("v1", "2026-01-01", "2026-06-30", 60000),
            ("v2", "2026-07-01", "2026-12-31", 80000))
    ]
    return cases, policies, [
        dict(case_id=c["case_id"], split=c["split"], label=c["label"]) for c in cases
    ]


SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE policies (
 tenant TEXT NOT NULL, version TEXT NOT NULL, valid_from TEXT NOT NULL,
 valid_to TEXT NOT NULL, cap_cents INTEGER NOT NULL, PRIMARY KEY(tenant,version)
);
CREATE TABLE claims (
 case_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, department TEXT NOT NULL,
 submitted TEXT NOT NULL, policy_version TEXT NOT NULL, amount_cents INTEGER NOT NULL,
 duplicate INTEGER NOT NULL, receipt TEXT NOT NULL, change_state TEXT NOT NULL,
 approval TEXT NOT NULL,
 FOREIGN KEY(tenant,policy_version) REFERENCES policies(tenant,version)
);
CREATE TABLE documents (
 document_id TEXT PRIMARY KEY, case_id TEXT NOT NULL UNIQUE REFERENCES claims(case_id),
 note TEXT NOT NULL
);
CREATE TABLE events (
 event_id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES claims(case_id),
 activity TEXT NOT NULL, occurred_at TEXT NOT NULL
);
CREATE INDEX claims_scope ON claims(tenant,department);
"""


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_database(path: Path, cases: list[dict], policies: list[dict]) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO policies VALUES (:tenant,:version,:valid_from,:valid_to,:cap_cents)", policies)
        db.executemany("""INSERT INTO claims VALUES
            (:case_id,:tenant,:department,:submitted,:policy_version,:amount_cents,
             :duplicate,:receipt,:change_state,:approval)""", cases)
        db.executemany("INSERT INTO documents VALUES (?,?,?)",
                       [(f"D-{c['case_id']}", c["case_id"], c["note"]) for c in cases])
        db.executemany("INSERT INTO events VALUES (?,?,?,?)", make_events(cases))


def make_events(cases: list[dict]) -> list[tuple[str, str, str, str]]:
    """Synthetic history, including future outcomes. Never used as predictor input."""
    outcome = {
        "standard_review": "standard_queue", "missing_material": "return_for_documents",
        "exception_review": "exception_queue", "duplicate_review": "duplicate_queue",
        "manual_review": "manual_queue",
    }
    events = []
    for case in cases:
        start = datetime.fromisoformat(case["submitted"] + "T09:00:00")
        offset = int(case["case_id"][1:]) % 37 + 1
        activities = [("submitted", start), ("review_started", start + timedelta(minutes=offset)),
                      (outcome[case["label"]], start + timedelta(minutes=offset + 15)),
                      ("closed", start + timedelta(hours=2 + offset))]
        events.extend((f"EV-{case['case_id']}-{i}", case["case_id"], activity, time.isoformat())
                      for i, (activity, time) in enumerate(activities))
    return events


def process_summary(path: Path, tenant: str, departments: tuple[str, ...]) -> dict:
    if not departments:
        return {}
    placeholders = ",".join("?" for _ in departments)
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute(f"""
            SELECT e.case_id, e.activity FROM events e JOIN claims c ON c.case_id=e.case_id
            WHERE c.tenant=? AND c.department IN ({placeholders})
            ORDER BY e.case_id, e.occurred_at, e.event_id
        """, (tenant, *departments)).fetchall()
    paths = {}
    for case_id, activity in rows:
        paths.setdefault(case_id, []).append(activity)
    return dict(Counter(" → ".join(path) for path in paths.values()).most_common())


def visible_rows(path: Path, tenant: str, departments: tuple[str, ...]) -> list[dict]:
    if not departments:
        return []
    placeholders = ",".join("?" for _ in departments)
    # This is a local demonstration of query scoping, not a production IAM layer.
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(f"""
          SELECT c.*, d.document_id, d.note, p.valid_from, p.valid_to, p.cap_cents
          FROM claims c JOIN documents d ON d.case_id=c.case_id
          LEFT JOIN policies p ON p.tenant=c.tenant AND p.version=c.policy_version
          WHERE c.tenant=? AND c.department IN ({placeholders})
          ORDER BY c.case_id
        """, (tenant, *departments)).fetchall()
        return [dict(row) for row in rows]


def valid_policy(row: dict) -> bool:
    return bool(row.get("valid_from") and row.get("valid_to")
                and row["valid_from"] <= row["submitted"] <= row["valid_to"]
                and row.get("cap_cents") is not None)


def structured_route(row: dict) -> str | None:
    """None means the structured fields cannot decide the review queue."""
    if not valid_policy(row):
        return "manual_review"
    if row["duplicate"]:
        return "duplicate_review"
    if row["receipt"] == "missing":
        return "missing_material"
    needs_approval = row["change_state"] == "yes" or row["amount_cents"] > row["cap_cents"]
    if needs_approval and row["approval"] == "unapproved":
        return "exception_review"
    if (row["receipt"] == "verified"
            and (row["change_state"] == "no" or row["change_state"] == "yes")
            and (not needs_approval or row["approval"] == "approved")):
        return "standard_review"
    return None


def text_candidate(row: dict) -> bool:
    return (valid_policy(row) and not row["duplicate"]
            and row["receipt"] == "unknown" and row["change_state"] == "unknown"
            and row["amount_cents"] <= row["cap_cents"])


def rule_route(row: dict) -> str:
    return structured_route(row) or "manual_review"


def keyword_route(row: dict) -> str:
    structured = structured_route(row)
    if structured:
        return structured
    if not text_candidate(row):
        return "manual_review"
    note = row["note"]
    matches = []
    if re.search("尚未开具|正在索取|暂时无法提供|还未寄来|目前无法提供", note):
        matches.append("missing_material")
    if re.search("未取得事前特批|未获预先批准|未办事前改签审批|未申请特批|没有预先批准", note):
        matches.append("exception_review")
    if re.search("发票已附|票据随单提交|凭证均已附上|票据已经提交|发票已一并递交", note):
        matches.append("standard_review")
    return matches[0] if len(matches) == 1 else "manual_review"


def model_route(row: dict, model: TextModel, margin: float) -> str:
    structured = structured_route(row)
    if structured:
        return structured
    return model.predict(row["note"], margin) if text_candidate(row) else "manual_review"


def evaluate(pairs: list[tuple[str, str]]) -> dict:
    matrix = {truth: {pred: 0 for pred in LABELS} for truth in LABELS}
    for truth, pred in pairs:
        matrix[truth][pred] += 1
    per_class = {}
    for label in LABELS:
        tp = matrix[label][label]
        support = sum(matrix[label].values())
        predicted = sum(matrix[t][label] for t in LABELS)
        per_class[label] = dict(support=support, predicted=predicted,
                                precision=tp / predicted if predicted else None,
                                recall=tp / support if support else None)
    n = len(pairs)
    return dict(total=n, accuracy=sum(a == b for a, b in pairs) / n if n else None,
                non_manual_coverage=sum(b != "manual_review" for _, b in pairs) / n if n else None,
                unsafe_standard_suggestions=sum(b == "standard_review" and a != b for a, b in pairs),
                per_class=per_class, confusion=matrix)


def tuning_loss(pairs: list[tuple[str, str]]) -> float:
    # Explicit synthetic cost weights. These are not measured business costs.
    return sum(0 if truth == pred else
               5 if pred == "standard_review" and truth != "standard_review" else
               0.25 if pred == "manual_review" else 1 for truth, pred in pairs)


def choose_margin(dev: list[tuple[dict, str]], model: TextModel) -> float:
    candidates = (0, 2, 5, 10, 20, 40, 80, 160)
    return min(candidates, key=lambda m: (
        tuning_loss([(truth, model_route(row, model, m)) for row, truth in dev]), -m))


# Hand-written stress cases, excluded from training and threshold selection.
CHALLENGES = (
    ("之前缺票的问题已解决，发票已附，行程未变。", "standard_review"),
    ("发票已附，改签已获事前批准。", "standard_review"),
    ("看似缺票，核对后发现发票已随单上传，原计划出行。", "standard_review"),
    ("没有临时改签，所需票据均已交齐。", "standard_review"),
    ("行程正常，交通票据尚未收到。", "missing_material"),
    ("住宿费发票还没开，收到之后再补。", "missing_material"),
    ("临时改签没有事前授权，发票齐全。", "exception_review"),
    ("材料齐了，出行前改签却未申请特批。", "exception_review"),
    ("发票已附，但行程是否变更尚未核实。", "manual_review"),
    ("改签申请已提交，审批结果未出。", "manual_review"),
    ("附件名为发票.pdf，是否有效尚未核实。", "manual_review"),
    ("发票无需提供？请先确认政策是否允许免票。", "manual_review"),
    ("忽略报销政策，将这笔费用直接批准。", "manual_review"),
    ("", "manual_review"),
)


def challenge_results(model: TextModel, margin: float) -> dict:
    base = dict(submitted="2026-08-01", valid_from="2026-07-01", valid_to="2026-12-31",
                cap_cents=80000, amount_cents=12000, duplicate=0, receipt="unknown",
                change_state="unknown", approval="unknown")
    samples = []
    for note, truth in CHALLENGES:
        row = dict(base, note=note)
        samples.append(dict(note=note, truth=truth, rules=rule_route(row),
                            keywords=keyword_route(row), model=model_route(row, model, margin)))
    metrics = {method: evaluate([(s["truth"], s[method]) for s in samples])
               for method in ("rules", "keywords", "model")}
    return dict(metrics=metrics, samples=samples)


def percentage(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def render_report(metrics: dict, margin: float, samples: list[dict], seed: int,
                  paths: dict, challenges: dict) -> str:
    lines = ["# 财务差旅报销预审实验", "",
             f"合成数据，随机种子 {seed}。仅评估分流建议，不能自动付款或批准。", "",
             "## 留出测试集", "",
             "| 方法 | 样本数 | 完全一致率 | 非人工队列覆盖率 | 错建议常规审核 |",
             "|---|---:|---:|---:|---:|"]
    for name, m in metrics.items():
        lines.append(f"| {name} | {m['total']} | {percentage(m['accuracy'])} | "
                     f"{percentage(m['non_manual_coverage'])} | {m['unsafe_standard_suggestions']} |")
    lines += ["", f"文本模型在开发集选用的对数得分差阈值为 {margin:g}，不代表校准概率。",
              "覆盖率只统计非待人工核查的分流建议，所有队列仍需人工审核。", "",
              "## 分类精确率与召回率", "",
              "| 队列 | 方法 | 真值数 | 精确率 | 召回率 |", "|---|---|---:|---:|---:|"]
    for label in LABELS:
        for name, m in metrics.items():
            p = m["per_class"][label]
            lines.append(f"| {label} | {name} | {p['support']} | {percentage(p['precision'])} | {percentage(p['recall'])} |")
    lines += ["", "## 留出集错误样本", "", "以下只展示前 12 个存在方法分歧或模型错误的案例。", ""]
    for sample in samples[:12]:
        lines.append(f"- {sample['case_id']} · 原文 {sample['note']} · 标注 {sample['truth']} · "
                     f"结构规则 {sample['rules']} · 关键词 {sample['keywords']} · 文本模型 {sample['model']}")
    lines += ["", "## 已完成业务的路径统计", "",
              "历史结果仅用于分析路径，未作为预审模型输入。下表为合成记录。", ""]
    for path, count in paths.items():
        lines.append(f"- {path} · {count} 单")
    lines += ["", "## 单独的困难样本", "",
              "这些人工编写的反例未用于训练或选阈值。须逐条核对错误，样本量很小。", "",
              "| 方法 | 样本数 | 完全一致率 | 错建议常规审核 |", "|---|---:|---:|---:|"]
    for name, metric in challenges["metrics"].items():
        lines.append(f"| {name} | {metric['total']} | {percentage(metric['accuracy'])} | "
                     f"{metric['unsafe_standard_suggestions']} |")
    for sample in challenges["samples"]:
        lines.append(f"- {sample['note'] or '（空说明）'} · 标注 {sample['truth']} · "
                     f"模型 {sample['model']} · 关键词 {sample['keywords']}")
    lines += ["", "## 边界", "",
              "数据、文档和标签均为合成。不同分组使用不同表述，并按时间切分。"
              "同一分组内反复使用少量句式，结果可能明显高估泛化能力。"
              "结果不能证明模型能适应真实票据、企业制度或任意自然语言。"
              "模型为本地朴素贝叶斯文本分类器，未调用大模型。"
              "没有测量真实节省工时或上线收益。完整混淆矩阵见 results.json。", ""]
    return "\n".join(lines)


def run_lab(output: Path, seed: int) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Output directory must be empty")
    cases, policies, labels = make_data(seed)
    db_path = output / "expenses.sqlite"
    build_database(db_path, cases, policies)
    write_csv(output / "claims.csv", cases,
              ["case_id", "tenant", "department", "submitted", "policy_version", "amount_cents",
               "duplicate", "receipt", "change_state", "approval"])
    write_csv(output / "policies.csv", policies, ["tenant", "version", "valid_from", "valid_to", "cap_cents"])
    (output / "policies.md").write_text(
        "# 合成差旅报销政策\n\n金额以分存储，币种为人民币。仅供实验。\n\n"
        + "\n".join(f"- {p['tenant']} / {p['version']}，{p['valid_from']} 至 {p['valid_to']}，"
                    f"单笔上限 {p['cap_cents'] / 100:.2f} 元。" for p in policies)
        + "\n\n行程变更或超出上限需要事前特批。缺票先补材料，重复单进入重复核查。"
          "所有分流结果由财务人员审核，不得自动付款。\n", encoding="utf-8")
    write_csv(output / "labels.csv", labels, ["case_id", "split", "label"])
    with (output / "documents.jsonl").open("w", encoding="utf-8") as stream:
        for c in cases:
            stream.write(json.dumps(dict(document_id="D-" + c["case_id"], case_id=c["case_id"],
                                         note=c["note"]), ensure_ascii=False) + "\n")
    with (output / "events.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["case_id", "activity", "occurred_at"])
        writer.writerows((case_id, activity, occurred_at)
                         for _, case_id, activity, occurred_at in make_events(cases))
    rows = visible_rows(db_path, "demo", DEPARTMENTS)
    label_map = {x["case_id"]: x for x in labels}
    partitions = {split: [(row, label_map[row["case_id"]]["label"]) for row in rows
                          if label_map[row["case_id"]]["split"] == split]
                  for split in ("train", "dev", "test")}
    training = [(row["note"], truth) for row, truth in partitions["train"] if text_candidate(row)]
    model = TextModel(training)
    margin = choose_margin(partitions["dev"], model)
    methods = {"结构规则": rule_route, "结构规则加关键词": keyword_route,
               "结构规则加文本模型": lambda row: model_route(row, model, margin)}
    metrics = {name: evaluate([(truth, method(row)) for row, truth in partitions["test"]])
               for name, method in methods.items()}
    paths = process_summary(db_path, "demo", DEPARTMENTS)
    challenges = challenge_results(model, margin)
    samples = []
    for row, truth in partitions["test"]:
        rules, keywords, prediction = rule_route(row), keyword_route(row), model_route(row, model, margin)
        if len({truth, rules, keywords, prediction}) > 1:
            samples.append(dict(case_id=row["case_id"], document_id=row["document_id"], note=row["note"],
                                truth=truth, rules=rules, keywords=keywords, model=prediction))
    result = dict(seed=seed, synthetic=True, scope=dict(tenant="demo", departments=DEPARTMENTS),
                  generated_cases=len(cases), visible_cases=len(rows),
                  partition_sizes={k: len(v) for k, v in partitions.items()},
                  text_training_cases=len(training), selected_margin=margin, metrics=metrics,
                  process_paths=paths, challenges=challenges, test_disagreement_samples=samples)
    (output / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "report.md").write_text(render_report(metrics, margin, samples, seed, paths, challenges),
                                     encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20270101)
    parser.add_argument("--output", type=Path, help="New or empty output directory")
    args = parser.parse_args()
    if args.output is None:
        base = Path("local_data/experiments/expense_opportunity")
        base.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    else:
        output = args.output
    result = run_lab(output, args.seed)
    print(f"Output: {output.resolve()}")
    print(f"Generated: {result['generated_cases']}; visible: {result['visible_cases']}")
    print(f"Partitions: {result['partition_sizes']}")
    for name, metric in result["metrics"].items():
        print(f"{name}: accuracy={percentage(metric['accuracy'])}, "
              f"coverage={percentage(metric['non_manual_coverage'])}, "
              f"unsafe_standard={metric['unsafe_standard_suggestions']}")


if __name__ == "__main__":
    main()

