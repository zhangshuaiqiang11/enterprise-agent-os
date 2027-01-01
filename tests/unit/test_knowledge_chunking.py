import pytest

from packages.knowledge import chunking, pipeline

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("strategy", ["parent_child", "semantic", "sentence", "rule"])
def test_new_strategies_preserve_source_and_bounds(strategy):
    source = ("合同金额为五百元。付款日期为月底。\n审批需要主管确认。\n" * 15)
    def embed(texts):
        return [[1.0, 0.0] if "合同" in t else [0.0, 1.0] for t in texts]
    spans = list(chunking.split(source, strategy, 100, 10, embed))
    assert spans
    assert all(0 <= s.start < s.end <= len(source) and s.end - s.start <= 100 for s in spans)
    assert all(s.context is not None for s in spans) if strategy == "parent_child" else all(
        s.context is None for s in spans)
    assert all(source[s.start:s.end].strip() for s in spans)


def test_semantic_boundaries_and_parent_context_are_used(monkeypatch):
    source = "采购合同生效。采购合同付款。员工请假。员工休假。"
    def embed(texts):
        return [[1, 0] if "采购" in t else [0, 1] for t in texts], "test"
    monkeypatch.setattr(pipeline, "_embed", lambda texts, model: embed(texts))
    config = dict(model="local-ngram-512-v1", size=100, overlap=0, strategy="semantic")
    rows = pipeline.build(source.encode(), "text/plain", config, lambda *args: None)
    assert [r["text"] for r in rows] == ["采购合同生效。采购合同付款。", "员工请假。员工休假。"]
    rows = pipeline.build(source.encode(), "text/plain", config | {"strategy": "parent_child"}, lambda *a: None)
    assert rows[0]["context"] == source
    edited = pipeline.build(source.encode(), "text/plain", config | {"strategy": "parent_child"},
                            lambda *a: None, {"0": "采购金额为 500 元。"})
    assert edited[0]["context"] is None


def test_token_boundaries_preserve_unicode(monkeypatch):
    class ByteEncoding:
        def encode(self, text, **kwargs):
            return list(text.encode())
        def decode_single_token_bytes(self, token):
            return bytes([token])
    monkeypatch.setattr(chunking, "token_encoding", lambda: ByteEncoding())
    source = "你好世界abc" * 30
    spans = list(chunking.token_spans(source, 100, 10))
    assert len(spans) > 1
    assert spans[0].start == 0 and spans[-1].end == len(source)
    assert all(len(source[s.start:s.end].encode()) <= 100 for s in spans)
    assert all(a.end >= b.start for a, b in zip(spans, spans[1:]))
