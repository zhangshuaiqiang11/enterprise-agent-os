from io import BytesIO
from zipfile import ZipFile

import pytest

from packages.knowledge import multimodal, pipeline
from packages.storage import ooxml
from packages.storage.file_security import FileValidationError, sniff_and_validate


def zipped(files):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return buffer.getvalue()


def test_word_and_spreadsheet_are_read_without_executing_formulas():
    word = zipped({
        "[Content_Types].xml": "wordprocessingml.document.main+xml",
        "word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                             '<w:p><w:r><w:t>合同金额 500 元</w:t></w:r></w:p></w:document>',
    })
    assert sniff_and_validate("合同.docx", word).mime_type == ooxml.DOCX
    assert "500" in next(ooxml.pages(word, ooxml.DOCX))
    rows = pipeline.build(word, ooxml.DOCX, dict(model="local-ngram-512-v1", strategy="fixed",
                          size=500, overlap=50), lambda *args: None)
    assert "500" in rows[0]["text"]
    excel = zipped({
        "[Content_Types].xml": "spreadsheetml.sheet.main+xml",
        "xl/workbook.xml": '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                           '<sheets><sheet name="报价" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                                   '<sheetData><row><c r="A1"><f>1+2</f><v>3</v></c></row></sheetData></worksheet>',
    })
    assert sniff_and_validate("报价.xlsx", excel).mime_type == ooxml.XLSX
    assert "A1: 3" in next(ooxml.pages(excel, ooxml.XLSX))
    with pytest.raises(FileValidationError):
        sniff_and_validate("伪装.docx", excel)


def test_visual_models_are_opt_in_and_citations_are_checked(monkeypatch):
    monkeypatch.delenv("KB_VISION_ENABLED", raising=False)
    monkeypatch.delenv("KB_GENERATION_ENABLED", raising=False)
    assert not multimodal.enabled() and not multimodal.generation_enabled()
    monkeypatch.setenv("KB_VISION_ENABLED", "1")
    monkeypatch.setenv("KB_VISION_MODEL", "qwen-vl")
    monkeypatch.setenv("KB_GENERATION_ENABLED", "1")
    monkeypatch.setenv("KB_ANSWER_MODEL", "qwen-vl")
    monkeypatch.setenv("KB_ANSWER_VISION", "1")
    calls = []
    def complete(model, content):
        calls.append((model, content))
        return "金额为 500 元 [1]"
    monkeypatch.setattr(multimodal, "complete", complete)
    hits = [dict(text="金额 500 元", filename="合同", page=1)]
    with multimodal.external_access(True):
        assert multimodal.recognize(b"image", "image/png")[0]
        assert "[1]" in multimodal.synthesize("金额？", hits, [(b"image", "image/png")])
    assert calls[-1][1][-1]["type"] == "image_url"
    monkeypatch.setattr(multimodal, "complete", lambda *args: "无引用 [9]")
    with pytest.raises(ValueError, match="引用"):
        multimodal.synthesize("金额？", hits)


def test_ocr_and_answer_models_are_independent_and_external_is_opt_in(monkeypatch):
    monkeypatch.setenv("KB_OCR_ENABLED", "1")
    monkeypatch.setenv("KB_OCR_MODEL", "qwen-vl-ocr")
    monkeypatch.setenv("KB_VISION_ENABLED", "1")
    monkeypatch.setenv("KB_VISION_MODEL", "qwen-vl")
    monkeypatch.setenv("KB_GENERATION_ENABLED", "1")
    monkeypatch.setenv("KB_ANSWER_MODEL", "answer-model")
    monkeypatch.setenv("KB_ANSWER_VISION", "0")
    calls = []
    monkeypatch.setattr(multimodal, "complete", lambda model, content: calls.append(model) or "合同")
    assert not multimodal.recognition_enabled()
    assert not multimodal.answer_vision_enabled()
    with multimodal.external_access(True):
        text, _ = multimodal.recognize(b"image", "image/png", describe=True)
    assert text == "合同" and calls == ["qwen-vl-ocr", "qwen-vl"]
    assert not multimodal.recognition_enabled()


@pytest.mark.asyncio
async def test_office_evidence_uses_only_the_pinned_attachment_page():
    import hashlib
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from apps.admin_api.routers.libraries import visual_evidence

    data = zipped({
        "[Content_Types].xml": "wordprocessingml.document.main+xml",
        "word/document.xml": "<document/>",
        **{f"word/media/image{i}.png": bytes([i]) for i in range(6)},
    })
    rev = SimpleNamespace(document_id="doc", version=3, mime=ooxml.DOCX,
                          object_key="original", digest=hashlib.sha256(data).hexdigest())
    db = SimpleNamespace(scalars=AsyncMock(return_value=[rev]), commit=AsyncMock())
    store = Mock()
    store.read_bytes.return_value = data
    hits = [dict(document_id="doc", page=1), dict(document_id="doc", page=2)]
    assert await visual_evidence(db, store, hits, {"doc": 2}) == []
    store.read_bytes.assert_not_called()
    assert await visual_evidence(db, store, hits[:1], {"doc": 3}) == []
    assert await visual_evidence(db, store, hits, {"doc": 3}) == [
        (bytes([i]), "image/png", 2) for i in range(4)
    ]
