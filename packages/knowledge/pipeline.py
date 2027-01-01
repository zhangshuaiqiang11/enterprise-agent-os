"""Synchronous indexing and search over a single, already authorized library."""

import json
import math
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from time import perf_counter

from packages.knowledge import agentic, chunking, retrieval, multimodal
from packages.storage import ooxml

MODELS = (retrieval.HASH_MODEL, retrieval.BGE_MODEL, retrieval.QWEN_MODEL)
NEW_MODELS = (retrieval.BGE_MODEL, retrieval.QWEN_MODEL)
MAX_CHUNKS = 2048
MAX_CANDIDATES = 4096
_HEADING = re.compile(r"(?m)^#{1,6}[ \t]+\S")
_CONTENT = re.compile(r"[^\W_]")


def _sections(text: str, markdown: bool):
    start = 0
    if markdown:
        for match in _HEADING.finditer(text):
            if text[start:match.start()].strip():
                yield start, text[start:match.start()]
            start = match.start()
    if text[start:].strip():
        yield start, text[start:]


def build(
    data: bytes, mime: str, config: dict, step: Callable[[str, str, str], None],
    edits: dict[str, str] | None = None,
) -> list[dict]:
    """Always recompute offsets from the original. Edits apply to individual chunks."""
    model, strategy = config.get("model"), config.get("strategy")
    size, overlap = config.get("size"), config.get("overlap")
    if model not in MODELS or strategy not in ("fixed", "structure", "semantic", "parent_child",
                                                "sentence", "rule", "fixed_token"):
        raise ValueError("不支持的向量模型或切分策略")
    if type(size) is not int or not 100 <= size <= 1500:
        raise ValueError("切片长度须为 100 到 1500 个字符")
    if type(overlap) is not int or not 0 <= overlap <= size // 2:
        raise ValueError("重叠长度须为 0 到切片长度的一半")
    if edits is None:
        edits = {}
    if not isinstance(edits, dict) or any(
        not isinstance(value, str) or not _CONTENT.search(value) or len(value) > 2000 or "\x00" in value
        for value in edits.values()
    ):
        raise ValueError("修订文本需包含文字或数字，不能含无效字符或超过 2000 字")

    step("解析与 OCR", "running", "提取文字并保留原页码")
    visual_note = ""
    if mime.startswith("image/"):
        text, provider = multimodal.recognize(data, mime, describe=True)
        pages = retrieval.parse_rich_document(text.encode(), "text/plain", pages_only=True)
        pages = [replace(page, metadata={**page.metadata, "ocr": True}) for page in pages]
    elif mime in (ooxml.DOCX, ooxml.XLSX):
        pages = []
        for number, text in enumerate(ooxml.pages(data, mime), 1):
            if number > 500 or len(text) > 2 * 1024 * 1024:
                raise ValueError("Office 文档内容过长，请拆分文件")
            pages.append(retrieval.Chunk(text, number, 0, len(text), number - 1))
        if multimodal.recognition_enabled():
            captions = []
            skipped = 0
            for image, image_mime in ooxml.images(data, mime):
                if len(captions) + skipped >= multimodal.MAX_IMAGES:
                    raise ValueError("Office 内嵌图片超过 20 张，请拆分文档")
                try:
                    caption, _ = multimodal.recognize(image, image_mime, describe=True)
                    captions.append(caption)
                except multimodal.NoImageText:
                    skipped += 1
            if skipped:
                visual_note = f" · {skipped} 张附图未识别到文字或说明"
            if captions:
                text = "文档附图识别\n" + "\n".join(captions)
                pages.append(retrieval.Chunk(text, len(pages) + 1, 0, len(text), len(pages),
                                            metadata={"ocr": True}))
        elif ooxml.has_images(data, mime):
            visual_note = " · 内嵌图片未提取，需启用视觉模型"
    else:
        pages = retrieval.parse_rich_document(data, mime, pages_only=True)
    if mime == "application/pdf" and multimodal.recognition_enabled():
        from collections import defaultdict
        captions = defaultdict(list)
        scanned_pages = {page.page for page in pages if page.metadata.get("ocr")}
        skipped = 0
        for page_no, image, image_mime in multimodal.pdf_images(data, scanned_pages):
            try:
                caption, _ = multimodal.recognize(image, image_mime, describe=True)
                captions[page_no].append(caption)
            except multimodal.NoImageText:
                skipped += 1
        if skipped:
            visual_note = f" · {skipped} 张附图未识别到文字或说明"
        pages = [replace(page, text=page.text + "".join(
            "\n[图片识别] " + caption + "\n" for caption in captions[page.page]
        )) for page in pages]
    elif mime == "application/pdf" and any(page.metadata.get("image_count") and
                                           not page.metadata.get("ocr") for page in pages):
        visual_note = " · 图文页的内嵌图片未提取，需启用视觉模型"
    scanned = sum(bool(page.metadata.get("ocr")) for page in pages)
    step("解析与 OCR", "done", f"内容段页 {len(pages)}，其中 OCR {scanned}{visual_note}")

    step("清洗文本", "running", "统一换行，清除不可见控制符，保留表格空格与制表符")
    cleaned = []
    for page in pages:
        text = page.text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u200b\ufeff]", "", text)
        if text.strip():
            cleaned.append(replace(page, text=text, end=len(text)))
    if not cleaned:
        raise ValueError("未提取到可检索的文字")
    step("清洗文本", "done", f"保留 {len(cleaned)} 页，共 {sum(len(page.text) for page in cleaned)} 字")

    fixed = strategy == "fixed"
    markdown = not fixed and mime.partition(";")[0].strip().lower() == "text/markdown"
    step("切分文本", "running", f"{strategy} · 每片上限 {size}，重叠预算 {overlap}")
    rows = []
    for page in cleaned:
        if strategy in ("fixed", "structure"):
            spans = ((offset + span.start, offset + span.end, None)
                     for offset, section in _sections(page.text, markdown)
                     for span in retrieval.parse_document(section.encode(), "text/plain",
                         chunk_size=size, overlap=overlap, fixed=fixed))
        else:
            spans = ((span.start, span.end, span.context) for span in chunking.split(
                page.text, strategy, size, overlap, embed=lambda texts: _embed(texts, model)[0]))
        for start, end, context in spans:
            original = page.text[start:end]
            if not _CONTENT.search(original):
                continue
            if len(rows) >= MAX_CHUNKS:
                raise ValueError("切片超过 2048 个，请拆分文档")
            index = len(rows)
            rows.append({
                "index": index, "page": page.page, "start": start, "end": end,
                "ocr": bool(page.metadata.get("ocr")), "context": context if not edits else None,
                "text": edits.get(str(index), original), "original": original, "model": model,
            })
    if not rows:
        raise ValueError("未提取到可检索的文字")
    if edits.keys() - {str(row["index"]) for row in rows}:
        raise ValueError("修订引用了不存在的切片，请核对原件与切分设置")
    changed = sum(row["original"] != row["text"] for row in rows)
    step("切分文本", "done", f"共 {len(rows)} 段，修订 {changed} 段")

    step("向量化", "running", model)
    vectors, backend = _embed([row["text"] for row in rows], model)
    if len(vectors) != len(rows):
        raise ValueError("生成的向量数与切片数不一致")
    for row, vector in zip(rows, vectors, strict=True):
        if not vector or len(vector) != len(vectors[0]) or not all(map(math.isfinite, vector)):
            raise ValueError("向量模型返回无效结果")
        row["vector"] = vector
    step("向量化", "done", f"{model} · {backend} · {len(rows)} 个 {len(vectors[0])} 维向量")
    return rows


def _answer(query: str, hits: list[dict]) -> str:
    # Preserve original hit numbers when a narrow field is absent from an earlier hit.
    from packages.knowledge.service import _answer as extract

    field = agentic.required_field(query)
    attributes = agentic.record_requirements(query)
    constraint = agentic.evidence_constraint(query)
    if not (field or attributes or constraint):
        return extract(query, hits)
    lines = []
    for number, hit in enumerate(hits, 1):
        text = hit["text"]
        if constraint:
            text = agentic.constraint_span(constraint, query, text, hit["filename"])
        if text and field:
            text = agentic.field_span(query, field, text)
        if text and attributes:
            text = agentic.record_span(attributes, text)
        if text:
            lines.append(f"{text} [{number}]")
    return "\n".join(lines) if lines else extract(query, [])


def subject_passages(rows: list[dict], subject: str) -> list[dict]:
    """Match the subject within a document title or within the evidence itself."""
    subject = re.escape(subject)
    title_name = re.compile(r"(?<![A-Za-z\u4e00-\u9fff])" + subject + r"(?![A-Za-z\u4e00-\u9fff])", re.IGNORECASE)
    person = re.compile(r"(?<![A-Za-z\u4e00-\u9fff])" + subject
                        + r"(?:(?![A-Za-z\u4e00-\u9fff])|(?=负责|参与|主导|担任|的))", re.IGNORECASE)
    # A filename only scopes the whole document when it is an individual
    # profile (or resume), and the source text independently names that person.
    named_profile = {
        row["document_id"] for row in rows
        if title_name.search(row["filename"]) and person.search(row["text"])
        and (re.search(r"简历|履历|个人介绍|个人档案|resume|curriculum vitae", row["filename"], re.I)
             or re.match(r"\s*" + subject + r"[_· -]", row["filename"], re.I))
    }
    matches = []
    for row in rows:
        if row["document_id"] in named_profile:
            matches.append(row)
            continue
        spans = [span for span in re.split(r"(?<=[。！？!?])|\n", row["text"]) if person.search(span)]
        if spans:
            matches.append({**row, "text": "\n".join(spans), "context": None})
    return matches


def search(
    query: str, rows: list[dict], model: str, top_k: int, recall_k: int, mode: str, rerank: bool,
    vector_source=None,
) -> dict:
    """Rows must already be ACL-filtered and scoped to published document versions."""
    if mode not in ("hybrid", "vector", "keyword") or model not in MODELS:
        raise ValueError("不支持的检索方式或向量模型")
    if (type(top_k) is not int or type(recall_k) is not int
            or not 1 <= top_k <= 20 or not top_k <= recall_k <= 100):
        raise ValueError("Top K 须为 1 到 20，每路召回数须在 Top K 到 100 之间")
    if len(rows) > MAX_CANDIDATES:
        raise ValueError("可见范围超过 4096 个切片，请缩小检索范围")
    steps = []
    started = perf_counter()

    def record(name: str, detail: str):
        nonlocal started
        now = perf_counter()
        steps.append({"name": name, "ms": round((now - started) * 1000, 3), "detail": detail})
        started = now

    query = query.strip()
    candidates = []
    for row in rows:
        if row.get("model", model) != model:
            raise ValueError("文档与查询使用的向量模型不同，请重建索引")
        item = {key: row[key] for key in ("document_id", "filename", "version", "index", "page", "text")}
        if row.get("context"):
            item["context"] = row["context"]
        item["edited"] = row["text"] != row["original"]
        if vector_source is not None:
            item["_id"] = row["passage_id"]
        elif mode != "keyword":
            item["embedding"] = row["vector"]
        candidates.append(item)
    record("准备候选", f"{len(candidates)} 个可检索片段")
    vector = None
    if mode != "keyword" and candidates and retrieval.terms_for_answer(query):
        (vector,), backend = _embed([query], model)
        record("问题向量化", f"{model} · {backend} · {len(vector)} 维")
    external_scores = None
    if vector_source is not None and mode != "keyword":
        external_scores = vector_source(vector, recall_k) if vector is not None else {}
        record("Milvus 向量召回", f"返回 {len(external_scores)} 个授权范围内的向量")
    ranked = retrieval.rank_content(
        query, candidates, query_vector=vector, semantic=model != retrieval.HASH_MODEL,
        recall_k=recall_k, mode=mode, rerank=rerank, steps=steps, external_scores=external_scores,
    )
    started = perf_counter()
    hits = ranked[:top_k]
    answer = _answer(query, hits)
    record("证据摘录", f"取前 {top_k} 段，实际命中 {len(hits)} 段")
    return {
        "hits": hits, "candidates": sorted(ranked, key=lambda row: row["rank_before"]),
        "steps": steps, "answer": answer,
    }


@lru_cache(maxsize=1)
def _bge_backends() -> tuple[str, ...]:
    # Some native builds abort during import. Probe once, outside the API process.
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-c", "import torch"], timeout=20,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ("NumPy",)
    return ("PyTorch", "NumPy") if result.returncode == 0 else ("NumPy",)


def _embed(texts: list[str], model: str) -> tuple[list[list[float]], str]:
    """Keep native library crashes out of the API. No plaintext in argv or temp files."""
    if model == retrieval.HASH_MODEL:
        return retrieval.embed_many(texts, model=model), "特征哈希"
    if model == retrieval.QWEN_MODEL:
        from .qwen_embedding import embed
        return embed(texts)

    payload = json.dumps(texts, ensure_ascii=False).encode()
    for backend in _bge_backends():
        try:
            process = subprocess.run(
                [sys.executable, "-B", "-m", "packages.knowledge.pipeline", backend],
                cwd=Path(__file__).resolve().parents[2],
                input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=180 if len(texts) > 1 else 45, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("BGE 推理超时，请拆分文档或检查本地模型服务") from exc
        except OSError as exc:
            raise ValueError("无法启动本地 BGE 推理进程") from exc
        if process.returncode == 0:
            try:
                return json.loads(process.stdout), backend
            except ValueError:
                raise ValueError("BGE 推理返回无效结果") from None
    raise ValueError("本地 BGE 不可用，请检查可选依赖和模型权重缓存")


def _numpy_bge(texts: list[str]) -> list[list[float]]:
    """CPU fallback for the same local BGE BERT checkpoint when torch cannot load."""
    import numpy as np
    from huggingface_hub import snapshot_download
    from safetensors.numpy import load_file
    from tokenizers import Tokenizer

    root = Path(snapshot_download(retrieval.BGE_MODEL, local_files_only=True))
    config = json.loads((root / "config.json").read_text())
    if (config["model_type"], config["hidden_act"], config["hidden_size"],
            config["num_hidden_layers"], config["num_attention_heads"],
            config["position_embedding_type"]) != ("bert", "gelu", 512, 4, 8, "absolute"):
        raise ValueError("本地模型架构与 BGE 中文小模型不符")
    weights = load_file(root / "model.safetensors")
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    heads = config["num_attention_heads"]
    width = config["hidden_size"] // heads
    erf = np.vectorize(math.erf, otypes=[np.float32])

    def norm(x, prefix):
        centered = x - x.mean(axis=-1, keepdims=True)
        deviation = np.sqrt((centered ** 2).mean(axis=-1, keepdims=True) + config["layer_norm_eps"])
        return centered / deviation * weights[prefix + ".weight"] + weights[prefix + ".bias"]

    def dense(x, prefix):
        return x @ weights[prefix + ".weight"].T + weights[prefix + ".bias"]

    def attention(x, prefix):
        q, k, v = (
            dense(x, prefix + ".self." + name).reshape(len(x), heads, width).transpose(1, 0, 2)
            for name in ("query", "key", "value")
        )
        logits = q @ k.transpose(0, 2, 1) / math.sqrt(width)
        probs = np.exp(logits - logits.max(axis=-1, keepdims=True))
        probs /= probs.sum(axis=-1, keepdims=True)
        context = (probs @ v).transpose(1, 0, 2).reshape(x.shape)
        return norm(x + dense(context, prefix + ".output.dense"), prefix + ".output.LayerNorm")

    results = []
    for text in texts:
        ids = tokenizer.encode(text).ids
        x = norm(
            weights["embeddings.word_embeddings.weight"][ids]
            + weights["embeddings.token_type_embeddings.weight"][0]
            + weights["embeddings.position_embeddings.weight"][:len(ids)],
            "embeddings.LayerNorm",
        )
        for i in range(config["num_hidden_layers"]):
            layer = f"encoder.layer.{i}"
            x = attention(x, layer + ".attention")
            hidden = dense(x, layer + ".intermediate.dense")
            hidden = 0.5 * hidden * (1 + erf(hidden / math.sqrt(2)))
            x = norm(x + dense(hidden, layer + ".output.dense"), layer + ".output.LayerNorm")
        results.append((x[0] / np.linalg.norm(x[0])).tolist())
    return results


def _bge_windows(texts: list[str], backend: str) -> list[list[float]]:
    # Reserve [CLS] and [SEP]. Weight windows by length so a tiny tail cannot
    # overwhelm the preceding 510 characters.
    windows = [text[i:i + 510] for text in texts for i in range(0, len(text), 510)]
    vectors = (_numpy_bge(windows) if backend == "NumPy" else
               retrieval.embed_many(windows, model=retrieval.BGE_MODEL))
    result = []
    start = 0
    for text in texts:
        end = start + math.ceil(len(text) / 510)
        sizes = [len(window) for window in windows[start:end]]
        pooled = [math.sumprod(col, sizes) for col in zip(*vectors[start:end], strict=True)]
        length = math.hypot(*pooled)
        result.append([component / length for component in pooled])
        start = end
    return result


if __name__ == "__main__":
    json.dump(_bge_windows(json.load(sys.stdin), sys.argv[1]), sys.stdout, allow_nan=False)
