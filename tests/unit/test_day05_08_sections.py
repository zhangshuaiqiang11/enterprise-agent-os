import pytest

from packages.knowledge import retrieval, service

pytestmark = pytest.mark.unit


def test_markdown_sections_keep_verbatim_offsets_and_parent():
    original = "# 客户记录\n\n## 已完成的试点\n输入 4096。\n\n## 新增的采购要求\n输入 16000。\n"
    chunks = retrieval.parse_rich_document(original.encode(), "text/markdown")
    sections = [c for c in chunks if c.element_type == "section"]
    assert [c.metadata["section_title"] for c in sections] == ["已完成的试点", "新增的采购要求"]
    assert all(c.parent_index == 0 and c.text == original[c.start:c.end] for c in sections)
    assert sections[1].metadata["level"] == 2


@pytest.mark.parametrize("query,expected", [
    ("当前采购要求是什么？", 0.20),
    ("最新采购要求是什么？", 0.20),
    ("对比历史和最新采购要求", 0.0),
    ("试点和当前采购要求分别是什么？", 0.0),
    ("采购要求是什么？", 0.0),
])
def test_temporal_boost_is_limited_to_current_only(query, expected):
    hit = {"element_type": "section", "metadata_json": {"level": 2, "section_title": "新增的采购要求"}}
    assert service._section_adjustment(hit, query) == expected
    hit["metadata_json"]["section_title"] = "已完成的试点"
    assert service._section_adjustment(hit, query) == (-0.15 if expected else 0.0)


def test_answer_preserves_section_conditions_and_citation_numbers():
    hits = [
        {"element_type": "section", "text": "## 新增需求\n输入 16000，峰值 8。", "matched_subqueries": ["甲"]},
        {"element_type": "text", "text": "旧试点 4096。", "matched_subqueries": ["甲"]},
        {"element_type": "section", "text": "## 现有需求\n输入 2048，峰值 16。", "matched_subqueries": ["乙"]},
    ]
    result = service._answer("最新需求分别是什么？", hits)
    assert "16000，峰值 8" in result and "[1]" in result
    assert "2048，峰值 16" in result and "[3]" in result
    assert "4096" not in result
