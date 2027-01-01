import math
import subprocess
from types import SimpleNamespace

import pypdf
import pytest

from packages.knowledge import pipeline as p, retrieval as r

pytestmark = pytest.mark.unit
CONFIG = dict(model=r.HASH_MODEL, size=100, overlap=10, strategy="structure")


def build(text, *, config=None, edits=None, mime="text/plain", events=None):
    def step(*args):
        if events is not None:
            events.append(args)
    return p.build(text.encode(), mime, config or CONFIG, step, edits)


def document(*chunks):
    return [dict(chunk, document_id="doc-a", version=2, filename="制度.md") for chunk in chunks]


def search(rows, query="报销", **kwargs):
    options = dict(model=r.HASH_MODEL, top_k=2, recall_k=3, mode="hybrid", rerank=True)
    return p.search(query, rows, **(options | kwargs))


def test_structured_and_fixed_cut_real_text_and_emit_stages():
    events = []
    source = "# 差旅\r\n报\u200b销\t规则\r\n# 采购\r\n联合审批"
    a, b = build(source, mime="text/markdown; charset=utf-8", events=events)
    assert a["original"] == a["text"] == "# 差旅\n报销\t规则\n"
    assert b["original"] == "# 采购\n联合审批"
    assert a["index"] == 0 and b["index"] == 1 and a["end"] == b["start"]
    assert [event[:2] for event in events] == [
        (name, status) for name in ("解析与 OCR", "清洗文本", "切分文本", "向量化")
        for status in ("running", "done")
    ]
    source = "字" * 80 + "。" + "文" * 30
    fixed = build(source, config=CONFIG | {"strategy": "fixed"})
    assert [part["text"] for part in fixed] == [source[:100], source[90:]]
    assert [part["text"] for part in build(source)] == [source[:81], source[71:]]


def test_ocr_does_not_renumber_pages_or_duplicate_child_spans(monkeypatch):
    blank = SimpleNamespace(images=[], extract_text=lambda **_: "")
    scan = SimpleNamespace(images=[{}], extract_text=lambda **_: "")
    pdf = SimpleNamespace(is_encrypted=False, pages=[blank, scan])
    monkeypatch.setattr(pypdf, "PdfReader", lambda _: pdf)
    monkeypatch.setattr(r, "_ocr_page", lambda *_: ("报销 | 500\n采购 | 100", [{}]))
    row, = build("%PDF-test", mime="application/pdf")
    assert row["page"] == 2 and row["ocr"] and row["index"] == 0


def test_rebuilding_an_edit_is_anchored_to_original_and_hides_it_in_search(monkeypatch):
    monkeypatch.setattr(r, "EMBEDDING_MODEL", "broken-global")
    source = "采购审批。"
    edited, = build(source, edits={"0": "差旅报销。"})
    assert edited["original"] == source
    assert edited["vector"] == r.embed_many(["差旅报销。"], model=r.HASH_MODEL)[0]
    assert r.EMBEDDING_MODEL == "broken-global"
    rows = document(edited)
    assert not search(rows, "采购")["hits"]
    result = search(rows)
    hit, = result["hits"]
    assert hit["edited"] and hit["text"] == "差旅报销。" and "[1]" in result["answer"]
    assert not ({"original", "embedding", "vector"} & hit.keys())
    assert source not in str(result)


@pytest.mark.parametrize("bad", [{"size": 99}, {"size": 1501}, {"overlap": -1}, {"overlap": 51},
                                  {"strategy": "bogus"}, {"model": "remote"}])
def test_invalid_split_configuration(bad):
    with pytest.raises(ValueError):
        build("资料", config=CONFIG | bad)


@pytest.mark.parametrize("edits", [{"7": "不存在"}, {"0": ""}, {"0": "a" * 2001}, {"0": "a\x00b"}])
def test_invalid_edits(edits):
    with pytest.raises(ValueError, match="修订"):
        build("资料", edits=edits)


def test_limits_and_model_mismatch_fail_before_embedding(monkeypatch):
    monkeypatch.setattr(r, "embed_many", lambda *a, **k: pytest.fail("unexpected embedding"))
    with pytest.raises(ValueError, match="2048"):
        build("# 文档\n" * 2049, mime="text/markdown")
    with pytest.raises(ValueError, match="4096"):
        search([{}] * 4097)
    with pytest.raises(ValueError, match="模型"):
        search([{"model": r.BGE_MODEL}])
    with pytest.raises(ValueError, match="Top K"):
        search([], top_k=3, recall_k=2)


def test_keyword_does_not_load_or_score_vectors(monkeypatch):
    rows = document(*build("报销 500 元。"))
    rows[0].pop("vector")
    monkeypatch.setattr(p, "_embed", lambda *a: pytest.fail("unexpected embedding"))
    result = search(rows, mode="keyword")
    hit, = result["hits"]
    assert hit["vector_rank"] is None and hit["lexical_rank"] == 1
    assert all("向量" not in step["name"] for step in result["steps"])


def test_vector_reranking_shows_pre_and_post_order(monkeypatch):
    rows = document(*build("# 报销节日住宿\n# 住宿报销", mime="text/markdown"))
    rows[0]["vector"], rows[1]["vector"] = [1, 0], [0.9, 0.4]
    monkeypatch.setattr(p, "_embed", lambda *a: ([[1, 0]], "test"))
    result = search(rows, "住宿报销", mode="vector", top_k=1)
    assert [hit["index"] for hit in result["candidates"]] == [0, 1]
    hit, = result["hits"]
    assert hit["index"] == 1 and hit["rank_after"] == 1 and hit["rank_before"] == 2
    assert hit["vector_rank"] == 2 and hit["lexical_rank"] is None
    raw = search(rows, "住宿报销", mode="vector", rerank=False)
    assert raw["hits"] == raw["candidates"]
    assert all(hit["rank_after"] == hit["rank_before"] for hit in raw["hits"])


def test_hybrid_limits_each_channel_then_deduplicates_and_times(monkeypatch):
    rows = document(*build("# 报销节日住宿\n# 住宿报销", mime="text/markdown"))
    rows[0]["vector"], rows[1]["vector"] = [1, 0], [0.9, 0.4]
    monkeypatch.setattr(p, "_embed", lambda *a: ([[1, 0]], "test"))
    result = search(rows, "住宿报销", top_k=1, recall_k=1)
    assert len(result["hits"]) == 1
    a, b = result["candidates"]
    assert a["lexical_rank"] == b["vector_rank"] == 1
    assert a["vector_rank"] is b["lexical_rank"] is None
    assert a["fusion_score"] == b["fusion_score"] == 0.5
    assert {"BM25 召回", "向量召回", "RRF 融合", "规则重排"} <= {s["name"] for s in result["steps"]}
    assert all(s["ms"] >= 0 and s["detail"] for s in result["steps"])
    assert sum(s["ms"] for s in result["steps"]) > 0
    assert len(search(rows, "住宿报销")["candidates"]) == 2


def test_only_semantic_model_can_rescue_a_lexical_miss(monkeypatch):
    rows = document(*build("差旅费限额。"))
    rows[0]["vector"] = [1, 0]
    monkeypatch.setattr(p, "_embed", lambda *a: ([[1, 0]], "test"))
    result = search(rows, "酒店能花多少钱")
    assert not result["hits"] and "没有足够证据" in result["answer"]
    rows[0]["model"] = r.BGE_MODEL
    hit, = search(rows, "酒店能花多少钱", model=r.BGE_MODEL)["hits"]
    assert hit["lexical_rank"] is None and hit["vector_score"] == 1


def test_missing_identifier_and_attribute_abstain():
    rows = document(*build("HR-101 报销规则，限额 500 元。"))
    assert not search(rows, "HR-10 报销规则")["hits"]
    result = search(rows, "HR-101 报销单号是多少")
    assert result["hits"] and "没有足够证据" in result["answer"]


def test_bge_failure_is_isolated_and_never_substitutes_a_hash(monkeypatch):
    def fail(cmd, **kwargs):
        assert "私密" not in str(cmd)
        assert kwargs["input"].decode() == '["私密"]'
        return SimpleNamespace(returncode=-6, stderr=b"private file path")
    monkeypatch.setattr(p, "_bge_backends", lambda: ("PyTorch", "NumPy"))
    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(ValueError, match="本地 BGE 不可用"):
        build("私密", config=CONFIG | {"model": r.BGE_MODEL})
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("inference", 45)
    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ValueError, match="超时"):
        build("私密", config=CONFIG | {"model": r.BGE_MODEL})


def test_cached_bge_cpu_matches_independent_per_head_reference():
    """Check the optional offline engine against unbatched float64 BERT equations."""
    from pathlib import Path

    np = pytest.importorskip("numpy")
    hub = pytest.importorskip("huggingface_hub")
    sf = pytest.importorskip("safetensors.numpy")
    pytest.importorskip("tokenizers")
    try:
        root = Path(hub.snapshot_download(r.BGE_MODEL, local_files_only=True))
    except OSError:
        pytest.skip("BGE weights are optional")
    if not all((root / name).exists() for name in ("vocab.txt", "model.safetensors", "tokenizer.json")):
        pytest.skip("BGE cache is incomplete")

    # This all-Chinese sample can be independently tokenized from the raw vocabulary.
    text = "摄影报价"
    # The vocabulary itself contains Unicode separators. Only LF delimits tokens.
    vocab = (root / "vocab.txt").read_text().split("\n")
    ids = [vocab.index(token) for token in ("[CLS]", *text, "[SEP]")]
    w = sf.load_file(root / "model.safetensors")

    def normalize(x, prefix):
        z = (x - x.mean(axis=1, keepdims=True)) / np.sqrt(x.var(axis=1, keepdims=True) + 1e-12)
        return z * w[prefix + ".weight"] + w[prefix + ".bias"]

    def project(x, prefix, rows=slice(None)):
        return np.einsum("nf,df->nd", x, w[prefix + ".weight"][rows]) + w[prefix + ".bias"][rows]

    x = w["embeddings.word_embeddings.weight"][ids].astype("float64")
    x += w["embeddings.position_embeddings.weight"][:len(ids)]
    x += w["embeddings.token_type_embeddings.weight"][0]
    x = normalize(x, "embeddings.LayerNorm")
    for layer in range(4):
        prefix = f"encoder.layer.{layer}."
        parts = []
        for head in range(8):
            rows = slice(head * 64, (head + 1) * 64)
            q, k, v = [project(x, prefix + "attention.self." + key, rows)
                       for key in ("query", "key", "value")]
            result = []
            for token in q:
                weights = [math.exp(sum(token * key) / 8) for key in k]
                result.append(np.average(v, weights=weights, axis=0))
            parts.append(result)
        context = np.concatenate(parts, axis=1)
        x = normalize(x + project(context, prefix + "attention.output.dense"),
                      prefix + "attention.output.LayerNorm")
        h = project(x, prefix + "intermediate.dense")
        h = np.vectorize(lambda value: value * math.erfc(-value / math.sqrt(2)) / 2)(h)
        x = normalize(x + project(h, prefix + "output.dense"), prefix + "output.LayerNorm")
    expected = x[0] / math.hypot(*x[0])
    vector, = p._numpy_bge([text])
    assert len(vector) == 512 and math.hypot(*vector) == pytest.approx(1)
    np.testing.assert_allclose(vector, expected, atol=2e-6)


def test_bge_long_text_embeds_tail(monkeypatch):
    def embed_windows(windows):
        assert windows == ["文" * 510, "尾"]
        return [[1, 0], [0, 1]]
    monkeypatch.setattr(p, "_numpy_bge", embed_windows)
    vector, = p._bge_windows(["文" * 510 + "尾"], "NumPy")
    assert vector == pytest.approx([510 / math.hypot(510, 1), 1 / math.hypot(510, 1)])
