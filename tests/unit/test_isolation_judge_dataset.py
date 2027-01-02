"""1000 条隔离评测集的规模和场景覆盖。"""

import json
from collections import Counter
from pathlib import Path


DATASET = Path(__file__).parents[2] / "packages/evaluation/datasets/isolation_judge_1000.jsonl"


def test_isolation_judge_dataset_has_1000_cases_and_100_scenarios():
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1000
    assert len({row["id"] for row in rows}) == 1000
    assert len({row["scenario"] for row in rows}) >= 100
    assert Counter(row["scenario"] for row in rows).most_common(1)[0][1] == 10
    assert {"conversation_isolation", "permissions", "approval_safety"} <= {row["dimension"] for row in rows}
