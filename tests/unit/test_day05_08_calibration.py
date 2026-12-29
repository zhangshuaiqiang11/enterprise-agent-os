"""Synthetic submissions only. Never fill or modify the operator's blind packets."""
import json

import pytest

from scripts.labs import day05_08_calibration as review

pytestmark = pytest.mark.unit


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def packet(tmp_path):
    cases, drafts = [], []
    for i in range(4):
        q = f"测试问题{i}"
        cases.append({
            "case_id": str(i), "trace_id": f"t-{i}", "abstention_correct": True,
            "must_abstain": False, "recall_at_5": 1.0, "answer_match": i < 2,
            "trace": {"query": q, "answer": f"摘答{i}", "route": "private",
                      "citations": [{"filename": "案例.md", "version": 2, "page": 1,
                                     "start": 1, "end": 3, "text": "证据", "score": 0.91}]},
        })
        drafts.append(["sample", q, f"预期{i}"])
    data = {
        "drafts": drafts, "questions_sha256": review._hash(drafts),
        "manifest": {}, "materials_sha256": review._hash({}),
        "runs": [{"id": variant, "dataset_version": "ds1", "report": {
            "model": "offline", "corpus_version": "v1", "variant": variant,
            "cases": cases,
        }} for variant in ("alpha", "beta")],
    }
    source, folder = tmp_path / "in.json", tmp_path / "blind"
    write(source, data)
    assert review.prepare(source, folder) == {
        "questions": 4, "traces": 8, "unique_outputs": 4, "human_ratings": 0, "rule_pass": 2,
    }
    return folder


def submit(folder, role, name, changes=None):
    path = folder / f"{role}.json"
    obj = review._load(path)
    obj["reviewer"] = name
    for row in obj["items"]:
        row["note"] = "合成样本第 1 页"
        row["ratings"] = dict.fromkeys(review.RUBRIC["dimensions"], "pass")
        row["ratings"]["critical"] = "no"
        row["ratings"].update((changes or {}).get(row["question"][-1], {}))
    write(path, obj)


def test_blind_review_is_empty_deduplicated_and_stripped(packet):
    for role in ("A", "B"):
        raw = (packet / f"{role}.json").read_text()
        for forbidden in ("alpha", "beta", "private", "score", "trace_id", "预期0"):
            assert forbidden not in raw
        data = json.loads(raw)
        assert not data["reviewer"] and len(data["items"]) == 4
        assert all(not any(item["ratings"].values()) for item in data["items"])
    with pytest.raises(ValueError, match="缺少评审人"):
        review.arbitrate(packet)
    with pytest.raises(FileExistsError):
        review.prepare(packet.parent / "in.json", packet)


def test_adjudicate_then_compare_rule_with_external_judge(packet):
    submit(packet, "A", "小甲", {"3": {"complete": "fail"}, "2": {"decision": "unsure"}})
    submit(packet, "B", "小乙", {"3": {"complete": "fail"}, "2": {"decision": "unsure"},
                               "1": {"critical": "yes"}})
    summary = review.arbitrate(packet)
    assert summary["disputes"] == 2
    assert summary["agreement"]["critical"]["agreement"] == .75
    assert summary["agreement"]["decision"]["unsure_items"] == 1
    assert summary["agreement"]["correct"]["kappa"] is None
    assert summary["agreement"]["complete"]["kappa"] == 1
    with pytest.raises(ValueError, match="缺少评审人"):
        review.score(packet)
    submit(packet, "adjudicator", "小甲")
    with pytest.raises(ValueError, match="第三人"):
        review.score(packet)
    submit(packet, "adjudicator", "小丙", {"1": {"critical": "yes"}})
    score = review.score(packet)
    assert score["confusion"] == {"tp": 1, "fp": 1, "tn": 1, "fn": 1}
    assert score["pass_precision"] == score["pass_recall"] == score["false_accept_rate"] == .5
    assert score["critical_false_accept_rate"] == 1
    assert len(score["critical_false_accepts"]) == 1
    judge = review._load(packet / "rule.json")
    judge["model"] = "synthetic-judge"
    judge["prompt_version"] = "v2"
    judge["predictions"][score["critical_false_accepts"][0]] = "fail"
    write(packet / "judge.json", judge)
    improved = review.score(packet, packet / "judge.json")
    assert improved["gold_sha256"] == score["gold_sha256"]
    assert improved["adjudication_sha256"] == score["adjudication_sha256"]
    assert improved["judge_sha256"] != score["judge_sha256"]
    assert improved["critical_false_accept_rate"] == 0
    assert improved["pass_precision"] == 1
    assert improved["pass_recall"] == .5


@pytest.mark.parametrize("defect", ["drop", "duplicate", "version", "input", "note", "dimension", "rater"])
def test_reject_invalid_or_nonindependent_reviews(packet, defect):
    submit(packet, "A", "alice")
    submit(packet, "B", "bob")
    path = packet / "B.json"
    data = review._load(path)
    rows = data["items"]
    if defect == "drop":
        rows.pop()
    elif defect == "duplicate":
        rows.append(rows[0])
    elif defect == "version":
        data["rubric"]["version"] = "other rubric"
    elif defect == "input":
        rows[0]["answer"] = "改写后的输出"
    elif defect == "note":
        rows[0]["note"] = " "
    elif defect == "dimension":
        rows[0]["ratings"]["decision"] = None
    else:
        data["reviewer"] = " ALICE "
    write(path, data)
    with pytest.raises(ValueError):
        review.arbitrate(packet)


def test_nondisputed_batch_no_denominator_and_freeze(packet):
    submit(packet, "A", "alice")
    submit(packet, "B", "bob")
    assert review.arbitrate(packet)["disputes"] == 0
    assert not (packet / "adjudicator.json").exists()
    assert review.score(packet)["critical_false_accept_rate"] is None
    judge = review._load(packet / "rule.json")
    judge["predictions"].popitem()
    write(packet / "bad.json", judge)
    with pytest.raises(ValueError, match="机评漏题"):
        review.score(packet, packet / "bad.json")
    submit(packet, "A", "changed")
    with pytest.raises(ValueError, match="冻结"):
        review.score(packet)


def test_reject_cross_version_runs(packet):
    data = review._load(packet.parent / "in.json")
    data["runs"][1]["report"]["corpus_version"] = "v2"
    write(packet.parent / "new.json", data)
    with pytest.raises(ValueError, match="版本不一致"):
        review.prepare(packet.parent / "new.json", packet.parent / "new")

def test_duplicate_prediction_keys_are_rejected(tmp_path):
    path = tmp_path / "dupe.json"
    path.write_text('{"predictions":{"x":"pass","x":"fail"}}')
    with pytest.raises(ValueError, match="重复键"):
        review._load(path)


def test_partial_credit_keeps_evidence_but_does_not_pass(packet):
    partial = {"complete": "fail", "decision": "fail"}
    changes = {"0": partial, "1": dict(partial, supported="fail"), "2": dict(partial, critical="yes")}
    submit(packet, "A", "甲", changes)
    submit(packet, "B", "乙", changes)
    review.arbitrate(packet)
    stats = review.score(packet)
    assert stats["outcomes"] == {"pass": 1, "partial": 1, "fail": 2}
    assert stats["full_resolution_rate"] == 0.25
