import math
from io import BytesIO

import pytest
import pypdf
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from packages.knowledge import retrieval as r

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def offline_model(monkeypatch):
    monkeypatch.setattr(r, "EMBEDDING_MODEL", r.HASH_MODEL)


@pytest.mark.parametrize("mime", ["text/plain", "text/markdown; charset=UTF-8", "text/csv", "application/json"])
def test_offsets_reproduce_original_text_even_with_unicode_and_bom(mime):
    text = "第一行测试。\r\n上海出差住宿费 🗂️ 上限 600 元。\n第二行测试。"
    spans = r.parse_document(text.encode("utf-8-sig"), mime, chunk_size=10, overlap=2)
    assert spans[0].start == 0 and spans[-1].end == len(text)
    assert spans[0].text.endswith("\n")
    for i, span in enumerate(spans):
        assert span.index == i and span.page == 1
        assert span.text == text[span.start:span.end]
        assert 0 < len(span.text) <= 10
        if i:
            assert span.start == spans[i-1].end - 2


def _pdf(*, encrypted=False):
    writer = PdfWriter()
    # A blank page before the text must not shift the page reference.
    writer.add_blank_page(width=300, height=300)
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 100 Td (Policy AB-123 travel limit 600) Tj ET")
    page[NameObject("/Contents")] = stream
    if encrypted:
        writer.encrypt("demo")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_is_page_local_and_verifiable():
    data = _pdf()
    source = PdfReader(BytesIO(data)).pages[1].extract_text()
    spans = r.parse_document(data, "application/pdf", chunk_size=15, overlap=4)
    assert len(spans) > 1
    assert "AB-123" in spans[0].text
    assert all(s.page == 2 and s.text == source[s.start:s.end] for s in spans)


@pytest.mark.parametrize("data,mime", [
    (b"  \n", "text/plain"),
    (b"\xff\xfe", "text/plain"),
    (b"\0", "text/plain"),
    (b"abc", "image/png"),
    (b"%PDF-bad", "application/pdf"),
    (_pdf(encrypted=True), "application/pdf"),
])
def test_reject_invalid_or_unreadable_files(data, mime):
    with pytest.raises(ValueError):
        r.parse_document(data, mime)


def test_overlap_limits_and_progress():
    with pytest.raises(ValueError):
        r.parse_document(b"a", "text/plain", chunk_size=1, overlap=1)
    with pytest.raises(ValueError, match="2048"):
        r.parse_document(b"a" * 2049, "text/plain", chunk_size=1, overlap=0)
    spans = r.parse_document("。！？。".encode(), "text/plain", chunk_size=2, overlap=1)
    assert [s.start for s in spans] == [0, 1, 2]


def _rows(*texts):
    return [
        {"text": text, "embedding": vector, "file_id": i, "page": 2, "index": i, "start": 0, "end": len(text)}
        for i, (text, vector) in enumerate(zip(texts, r.embed_many(list(texts))))
    ]


def test_hash_normalization_and_batch_consistency():
    inputs = ["报销流程", "HR-101", "ＨＲ-１０１"]
    vectors = r.embed_many(inputs)
    assert len(vectors[0]) == 512
    assert math.hypot(*vectors[0]) == pytest.approx(1.0)
    assert vectors[1] == vectors[2] == r.embed("hr-101")


@pytest.mark.parametrize("query,expected", [
    ("上海住宿报销上限是多少？", 0),
    ("怎样申请年假", 1),
    ("hr-101", 2),
])
def test_chinese_and_identifiers_have_traceable_scores(query, expected):
    rows = _rows("上海住宿报销上限每天 600 元。", "申请年假须提前三日。", "HR-101 笔记本领用制度。")
    result, = r.rank(query, rows, top_k=1)
    assert result["file_id"] == expected and result["page"] == 2
    assert "embedding" not in result and "embedding" in rows[expected]
    assert result["lexical_score"] > 0
    assert 0 < result["fusion_score"] <= 1 and 0 < result["score"] <= 1
    assert -1 <= result["vector_score"] <= 1


def test_no_evidence_abstains_despite_hash_collisions_or_generic_words():
    rows = _rows("员工可以申请年假。")
    rows[0]["embedding"] = r.embed("如何申请退款金额的银行卡补领手续")
    assert not r.rank("如何申请退款金额的银行卡补领手续", rows)
    assert not r.rank("是否可以？", rows)
    assert not r.rank("今天天气怎么样", rows)
    assert not r.rank("", rows)


def test_semantic_rescue_and_low_similarity_rejection():
    rows = [
        {"text": "差旅费限额", "embedding": [0.8, 0.6]},
        {"text": "人事制度", "embedding": [0.3, 0.7]},
    ]
    result, = r.rank("酒店能花多少钱", rows, query_vector=[1, 0])
    assert result["text"] == rows[0]["text"]
    assert result["lexical_score"] == 0 and result["vector_score"] == 0.8


def test_reranking_rewards_an_exact_phrase_over_slight_vector_lead():
    rows = [
        {"text": "报销节日住宿", "embedding": [1, 0]},
        {"text": "住宿报销", "embedding": [0.9, 0.4]},
    ]
    a, b = r.rank("住宿报销", rows, query_vector=[1, 0])
    assert a["vector_score"] < b["vector_score"] and a["score"] > b["score"]


@pytest.mark.parametrize("broken", [[], [1], [float("nan"), 1], [0, float("inf")]])
def test_invalid_vectors_are_rejected(broken):
    with pytest.raises(ValueError):
        r.rank("报销", [{"text": "报销", "embedding": broken}], query_vector=[1, 0])


def test_model_misconfiguration_fails_closed(monkeypatch):
    monkeypatch.setattr(r, "EMBEDDING_MODEL", "typo")
    with pytest.raises(ValueError, match="KNOWLEDGE_EMBEDDING_MODEL"):
        r.embed("你好")


def test_similar_identifier_cannot_substitute_for_explicit_code():
    rows = _rows("HR-101 报销流程")
    assert not r.rank("HR-10 报销流程", rows, query_vector=rows[0]["embedding"])
    assert r.terms_for_answer("如何报销") & r.terms_for_answer("报销审批") == {"报销"}


def test_selected_bge_model_uses_semantic_recall_without_explicit_query_vector(monkeypatch):
    monkeypatch.setattr(r, "EMBEDDING_MODEL", r.BGE_MODEL)
    monkeypatch.setattr(r, "embed_many", lambda texts: [[1.0, 0.0] for _ in texts])
    rows = [{"text": "差旅费限额", "embedding": [0.8, 0.6]}]
    hit, = r.rank("酒店能花多少钱", rows)
    assert hit["lexical_score"] == 0 and hit["vector_score"] == 0.8


def test_rich_parser_keeps_page_parent_table_cells_and_geometry(monkeypatch):
    class Page:
        images = [{"x0": 12, "top": 18, "x1": 88, "bottom": 95}]

        @staticmethod
        def extract_text(extraction_mode=None):
            return "前言\r\n图 1 相机结构\n拍摄模式说明\n设备       分辨率\r\nPocket 3   4K\n下一节"

    class Pdf:
        pages = [Page()]
        is_encrypted = False

        def __init__(self, *_):
            pass

    monkeypatch.setattr(pypdf, "PdfReader", Pdf)
    chunks = r.parse_rich_document(b"%PDF-fixture", "application/pdf", chunk_size=64, overlap=8)
    parent, = [chunk for chunk in chunks if chunk.element_type == "parent"]
    table, = [chunk for chunk in chunks if chunk.element_type == "table"]
    figure, = [chunk for chunk in chunks if chunk.element_type == "figure_caption"]
    assert table.parent_index == parent.index
    assert "Pocket 3 | 4K" in table.metadata["normalized_table"]
    assert table.text == "设备       分辨率\r\nPocket 3   4K"
    assert figure.text == "图 1 相机结构"
    for child in chunks[1:]:
        assert child.text == parent.text[child.start:child.end]
    assert table.metadata["rows"] == 2 and table.metadata["columns"] == 2
    assert figure.metadata["page_image_index"] == 0
    assert figure.metadata["geometry_available"] is False


def test_rich_parser_preserves_ocr_boxes_for_scanned_pages(monkeypatch):
    class Page:
        images = [{"x0": 0, "top": 0, "x1": 400, "bottom": 500}]

        @staticmethod
        def extract_text(extraction_mode=None):
            return ""

    class Pdf:
        pages = [Page()]
        is_encrypted = False

        def __init__(self, *_):
            pass

    monkeypatch.setattr(pypdf, "PdfReader", Pdf)
    monkeypatch.setattr(
        r,
        "_ocr_page",
        lambda _data, _page_no: ("摄影参数：分辨率 4K。", [{"text": "摄影参数：分辨率 4K。", "bbox": [3, 7, 80, 20]}]),
    )
    chunks = r.parse_rich_document(b"%PDF-scan", "application/pdf")
    text_chunk = next(chunk for chunk in chunks if chunk.element_type == "ocr_text")
    assert text_chunk.metadata["ocr_lines"][0]["bbox"] == [3, 7, 80, 20]
    assert text_chunk.parent_index == 0


def test_ocr_reconstructs_two_columns_before_cutting_text(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    table = ["block_num\tpar_num\tline_num\ttext\tleft\ttop\twidth\theight\tconf"]
    for i, line in enumerate(("摄影视频", "参数格式"), 1):
        for x, word in zip((10, 30, 400, 420), line):
            table.append(f"1\t1\t{i}\t{word}\t{x}\t{i*30}\t20\t20\t95")

    def run(cmd, **kwargs):
        if cmd[0] == "pdftoppm":
            Path(cmd[-1] + ".png").touch()
            return SimpleNamespace(returncode=0)
        assert "tessedit_create_tsv=1" in cmd
        return SimpleNamespace(returncode=0, stderr="", stdout="\n".join(table))

    monkeypatch.setattr(r.shutil, "which", lambda command: command)
    monkeypatch.setattr(r.subprocess, "run", run)
    text, lines = r._ocr_page(b"%PDF-mock", 1, resolution=72)
    assert text == "摄影\n参数\n视频\n格式"
    assert lines[2]["bbox"] == [400, 30, 440, 50]
    assert lines[2]["confidence"] == 95


def test_ocr_rejects_silent_language_fallback(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    def run(cmd, **kwargs):
        if cmd[0] == "pdftoppm":
            Path(cmd[-1] + ".png").touch()
        return SimpleNamespace(returncode=0, stderr="Failed loading language 'chi_sim'")

    monkeypatch.setattr(r.shutil, "which", lambda command: command)
    monkeypatch.setattr(r.subprocess, "run", run)
    with pytest.raises(ValueError, match="chi_sim"):
        r._ocr_page(b"%PDF-mock", 1)



def test_pdf_permits_only_passwordless_general_extraction():
    from pypdf.constants import UserAccessPermissions

    def protected(permissions):
        writer = PdfWriter(clone_from=BytesIO(_pdf()))
        writer.encrypt("", "test-owner", permissions_flag=permissions)
        stream = BytesIO()
        writer.write(stream)
        return stream.getvalue()

    accessible = protected(UserAccessPermissions.EXTRACT)
    restricted = protected(UserAccessPermissions.EXTRACT_TEXT_AND_GRAPHICS)
    for parser in (r.parse_document, r.parse_rich_document):
        assert "AB-123" in parser(accessible, "application/pdf")[0].text
        with pytest.raises(ValueError):
            parser(restricted, "application/pdf")
        with pytest.raises(ValueError):
            parser(_pdf(encrypted=True), "application/pdf")
