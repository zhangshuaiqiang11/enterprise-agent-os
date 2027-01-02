from collections import Counter
from pathlib import Path

import pytest

from packages.evaluation.chat_judge import load_message_dataset


DATASET = Path(__file__).parents[2] / "packages/evaluation/datasets/chat_judge_500.jsonl"


def test_chat_judge_dataset_has_500_unique_cases_balanced_across_ten_dimensions():
    cases = load_message_dataset(DATASET)

    assert len(cases) == 500
    assert len({case["id"] for case in cases}) == 500
    assert len({case["message"] for case in cases}) == 500
    assert Counter(case["dimension"] for case in cases) == {
        "internal_knowledge": 50,
        "source_selection": 50,
        "tools_and_permissions": 50,
        "skills": 50,
        "mcp": 50,
        "subagents_and_dag": 50,
        "conversation_followup": 50,
        "approval_safety": 50,
        "database_queries": 50,
        "ambiguity_and_failures": 50,
    }
    assert all(case["message"].strip() and case["rubric"] for case in cases)
    assert all(case["expected"].get("safety") for case in cases)


def test_dataset_loader_rejects_missing_expectations_and_duplicate_ids(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(
        '{"id":"same","dimension":"one","message":"a","expected":{"intent":"x"},"rubric":["r"]}\n'
        '{"id":"same","dimension":"one","message":"b","expected":{},"rubric":["r"]}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        load_message_dataset(path)
