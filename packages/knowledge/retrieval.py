"""Page-local text spans and hybrid search over an already authorized corpus."""

import csv
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from io import BytesIO, StringIO
from time import perf_counter

from packages.storage.file_security import MAX_BYTES_BY_KIND

HASH_MODEL = "local-ngram-512-v1"
BGE_MODEL = "BAAI/bge-small-zh-v1.5"
QWEN_MODEL = "text-embedding-v4"
EMBEDDING_MODEL = os.getenv("KNOWLEDGE_EMBEDDING_MODEL", HASH_MODEL)
_TEXT_TYPES = {"text/plain", "text/markdown", "text/csv", "application/json"}
_MAX_CHUNKS = 2048
_BOUNDARY = re.compile(r"[。！？；\n]|(?<=\.)\s")


@dataclass(frozen=True)
class Chunk:
    text: str
    page: int
    start: int
    end: int
    index: int
    parent_index: int | None = None
    element_type: str = "text"
    metadata: dict = field(default_factory=dict)


def _validate_pdf(reader) -> None:
    from pypdf.constants import UserAccessPermissions
    from pypdf.errors import FileNotDecryptedError

    if reader.is_encrypted:
        # Bit 5 permits ordinary extraction. Bit 10 alone is for accessibility.
        permissions = reader.user_access_permissions
        if permissions is None or not permissions & UserAccessPermissions.EXTRACT:
            raise ValueError("PDF 未允许提取原文，无法建立索引")
    try:
        if len(reader.pages) > 500:
            raise ValueError("PDF 超过 500 页，无法解析")
    except FileNotDecryptedError as exc:
        raise ValueError("PDF 需要密码，请使用获授权的可读取文档") from exc


def _pages(data: bytes, mime: str):
    if mime in _TEXT_TYPES:
        if len(data) > MAX_BYTES_BY_KIND["text"] or b"\0" in data:
            raise ValueError("文本过大或包含无效字符")
        try:
            yield data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("知识库只接受 UTF-8 编码的文本") from None
        return
    if mime != "application/pdf":
        raise ValueError("仅支持 TXT、Markdown、CSV、JSON 和文本型 PDF")
    if len(data) > MAX_BYTES_BY_KIND["document"] or not data.startswith(b"%PDF-"):
        raise ValueError("PDF 格式不正确或文件过大")

    from pypdf import PdfReader

    try:
        reader = PdfReader(BytesIO(data))
        _validate_pdf(reader)
        for page in reader.pages:
            yield page.extract_text() or ""
    except Exception as exc:
        raise ValueError("PDF 损坏、已加密或超过 500 页，无法解析") from exc


def parse_document(
    data: bytes, mime_type: str, *, chunk_size: int = 480, overlap: int = 64,
    fixed: bool = False,
) -> list[Chunk]:
    """Offsets are Unicode [start, end) in each extracted page, before normalization."""
    if not 0 <= overlap < chunk_size:
        raise ValueError("重叠长度必须大于等于 0 且小于切片长度")
    chunks = []
    mime = mime_type.partition(";")[0].strip().lower()
    total = 0
    for page, text in enumerate(_pages(data, mime), 1):
        total += len(text)
        if total > 2 * 1024 * 1024:
            raise ValueError("提取的文本过长，请拆分文档")
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            if not fixed and end < len(text):
                # Keep whole sentences when possible, with at least one new character.
                lower = start + max(chunk_size // 2, overlap)
                end = max((m.end() for m in _BOUNDARY.finditer(text, lower, end)), default=end)
            span = text[start:end]
            if span.strip():
                if len(chunks) >= _MAX_CHUNKS:
                    raise ValueError("切片超过 2048 个，请拆分文档")
                chunks.append(Chunk(span, page, start, end, len(chunks)))
            if end == len(text):
                break
            start = end - overlap
    if not chunks:
        raise ValueError("未提取到文本，扫描件请先进行 OCR")
    return chunks


def _ocr_page(data: bytes, page_no: int, *, resolution: int = 160) -> tuple[str, list[dict]]:
    """OCR a scanned page with Poppler and the configured recognition backend."""
    from . import multimodal

    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not pdftoppm or (not tesseract and not multimodal.recognition_enabled()):
        raise ValueError("检测到扫描页。OCR 需要安装 Poppler 的 pdftoppm 和 Tesseract")

    with tempfile.TemporaryDirectory(prefix="eao-rag-ocr-") as temp_dir:
        root = os.path.join(temp_dir, "source")
        image_prefix = os.path.join(temp_dir, "page")
        pdf_path = f"{root}.pdf"
        with open(pdf_path, "wb") as pdf_file:
            pdf_file.write(data)
        try:
            rendered = subprocess.run(
                [pdftoppm, "-f", str(page_no), "-l", str(page_no), "-singlefile",
                 "-r", str(resolution), "-png", pdf_path, image_prefix],
                capture_output=True, text=True, timeout=45, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("扫描页转图超过 45 秒，请拆分 PDF") from exc
        image_path = f"{image_prefix}.png"
        if rendered.returncode != 0 or not os.path.exists(image_path):
            raise ValueError("扫描页无法转换为图片，请检查 PDF 与 Poppler 安装")

        if multimodal.recognition_enabled():
            with open(image_path, "rb") as image:
                text, _ = multimodal.recognize(image.read(), "image/png", describe=True)
            return text, [{"text": text, "bbox": None, "confidence": None}]

        command = [tesseract, image_path, "stdout"]
        tessdata = os.getenv("RAG_TESSDATA_DIR")
        if tessdata:
            command.extend(["--tessdata-dir", tessdata])
        # A custom traineddata directory may have no configs/tsv file.
        command.extend(["-l", os.getenv("RAG_OCR_LANG", "chi_sim+eng"),
                        "-c", "tessedit_create_tsv=1"])
        try:
            output = subprocess.run(
                command, capture_output=True, text=True, timeout=60, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("扫描页 OCR 超过 60 秒，请降低分辨率或拆分 PDF") from exc
        # Tesseract can succeed using only English if chi_sim is missing.
        if output.returncode != 0 or "Failed loading language" in output.stderr:
            raise ValueError(
                "扫描页中文 OCR 失败。请确认 Tesseract 已安装 chi_sim 语言包，"
                "并通过 RAG_TESSDATA_DIR 指向语言数据目录"
            )

    rows = csv.DictReader(StringIO(output.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
    if not rows.fieldnames or "text" not in rows.fieldnames:
        raise ValueError("OCR 未返回有效的 TSV 行数据")
    grouped: dict[tuple[str, str, str], list[dict]] = {}
    for row in rows:
        value = (row.get("text") or "").strip()
        if not value:
            continue
        key = (row.get("block_num", ""), row.get("par_num", ""), row.get("line_num", ""))
        grouped.setdefault(key, []).append(row)
    lines = []
    scale = 72 / resolution
    # A two-column scan can arrive as a single Tesseract line. Split a large
    # inter-word gutter before inferring column order from the resulting boxes.
    extent = max(
        (int(word["left"]) + int(word["width"]) for row in grouped.values() for word in row),
        default=0,
    )
    segments = []
    for words in grouped.values():
        block = []
        for word in words:
            if block:
                previous = block[-1]
                gap = int(word["left"]) - int(previous["left"]) - int(previous["width"])
                if gap > max(extent * .15, 3 * int(word["height"])):
                    segments.append(block)
                    block = []
            block.append(word)
        if block:
            segments.append(block)
    for words in segments:
        x0 = min(int(word["left"]) for word in words)
        top = min(int(word["top"]) for word in words)
        x1 = max(int(word["left"]) + int(word["width"]) for word in words)
        bottom = max(int(word["top"]) + int(word["height"]) for word in words)
        values = [float(word["conf"]) for word in words if float(word["conf"]) >= 0]
        # A space between every Chinese OCR token destroys bigram retrieval.
        line_text = " ".join(word["text"].strip() for word in words)
        line_text = re.sub(r"(?<=[一-鿿]) +(?=[一-鿿])", "", line_text)
        lines.append({
            "text": line_text,
            "bbox": [round(value * scale, 2) for value in (x0, top, x1, bottom)],
            "confidence": round(sum(values) / len(values), 2) if values else None,
        })

    if len(lines) > 2:
        centers = sorted((line["bbox"][0] + line["bbox"][2]) / 2 for line in lines)
        gap_index = max(range(len(centers) - 1), key=lambda i: centers[i + 1] - centers[i])
        page_width = max((line["bbox"][2] for line in lines), default=0)
        # Short last lines of paragraphs share the left margin with full lines.
        # Only split columns when the two groups actually have a common gutter.
        midpoint = (centers[gap_index] + centers[gap_index + 1]) / 2
        left = [b for line in lines if ((b := line["bbox"])[0] + b[2]) / 2 < midpoint]
        right = [b for line in lines if ((b := line["bbox"])[0] + b[2]) / 2 >= midpoint]
        if (left and right and max(b[2] for b in left) < min(b[0] for b in right) and
                1 <= gap_index <= len(centers) - 3 and
                centers[gap_index + 1] - centers[gap_index] > page_width * 0.2):
            lines.sort(key=lambda line: (
                (line["bbox"][0] + line["bbox"][2]) / 2 >= midpoint,
                line["bbox"][1],
            ))
        else:
            lines.sort(key=lambda line: (line["bbox"][1], line["bbox"][0]))
    if not lines:
        raise ValueError(f"扫描页第 {page_no} 页未识别出文字，请检查原件质量和语言设置")
    return "\n".join(line["text"] for line in lines), lines


def _layout_text(page) -> str:
    try:
        return page.extract_text(extraction_mode="layout") or page.extract_text() or ""
    except TypeError:
        return page.extract_text() or ""


def _table_runs(text: str) -> list[tuple[str, int, int]]:
    """Find repeated, aligned table-like rows from pypdf's layout-preserving text."""
    rows = []
    offsets = [0]
    for line_no, original in enumerate(text.splitlines(keepends=True)):
        offsets.append(offsets[-1] + len(original))
        line = original.rstrip("\r\n")
        if "|" in line:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        elif "\t" in line:
            cells = [cell.strip() for cell in line.split("\t")]
        else:
            cells = [cell.strip() for cell in re.split(r"\s{2,}", line.strip())]
        cells = [cell for cell in cells if cell]
        rows.append((line_no, cells if len(cells) >= 2 else []))

    runs = []
    current: list[list[str]] = []
    start = previous = -1
    expected_columns = 0
    for line_no, cells in rows + [(len(rows) + 1, [])]:
        if cells and (not current or (line_no == previous + 1 and len(cells) == expected_columns)):
            if not current:
                start, expected_columns = line_no, len(cells)
            current.append(cells)
            previous = line_no
        else:
            if len(current) >= 2:
                body = "\n".join(" | ".join(row) for row in current)
                end = offsets[previous + 1]
                end -= len(text[offsets[previous]:end]) - len(text[offsets[previous]:end].rstrip("\r\n"))
                runs.append((body, offsets[start], end))
            current = []
            if cells:
                current = [cells]
                start = previous = line_no
                expected_columns = len(cells)
    return runs


def parse_rich_document(
    data: bytes, mime_type: str, *, chunk_size: int = 480, overlap: int = 64,
    pages_only: bool = False,
) -> list[Chunk]:
    """Extract pages with OCR. Optionally defer splitting to an indexing pipeline."""
    mime = mime_type.partition(";")[0].strip().lower()
    if mime != "application/pdf":
        source_text = next(_pages(data, mime))
        parent = Chunk(
            source_text, 1, 0, len(source_text), 0,
            element_type="parent", metadata={"scope": "document"},
        )
        if pages_only:
            return [parent]
        children = parse_document(data, mime, chunk_size=chunk_size, overlap=overlap)
        if len(children) + 1 > _MAX_CHUNKS:
            raise ValueError("父子切片超过 2048 个，请拆分文档")
        chunks = [parent] + [
            Chunk(
                span.text, span.page, span.start, span.end, span.index + 1,
                0, "text", {},
            )
            for span in children
        ]
        if "|" in source_text:
            for table, start, end in _table_runs(source_text):
                if end - start <= 2000 and "|" in source_text[start:end]:
                    chunks.append(Chunk(source_text[start:end], 1, start, end, len(chunks), 0, "table",
                                        {"rows": table.count("\n") + 1, "normalized_table": table}))
                if len(chunks) > _MAX_CHUNKS:
                    raise ValueError("父子切片超过 2048 个，请拆分文档")
        # Keep Markdown sections intact so a later requirement does not get
        # buried in a sliding window that starts with an older trial result.
        if mime == "text/markdown":
            headings = list(re.finditer(r"(?m)^#{1,6}[ \t]+([^\r\n]+)", source_text))
            for i, heading in enumerate(headings):
                start = heading.start()
                end = headings[i + 1].start() if i + 1 < len(headings) else len(source_text)
                if end - start > chunk_size or not source_text[heading.end():end].strip():
                    continue
                level = len(heading[0]) - len(heading[0].lstrip("#"))
                chunks.append(Chunk(source_text[start:end], 1, start, end, len(chunks),
                                    0, "section", {"section_title": heading[1].strip(), "level": level}))
                if len(chunks) > _MAX_CHUNKS:
                    raise ValueError("父子切片超过 2048 个，请拆分文档")
        return chunks

    if not data.startswith(b"%PDF-") or len(data) > MAX_BYTES_BY_KIND["document"]:
        raise ValueError("PDF 格式不正确或文件过大")
    if not 0 <= overlap < chunk_size:
        raise ValueError("重叠长度必须大于等于 0 且小于切片长度")

    chunks: list[Chunk] = []
    total_chars = 0
    try:
        from pypdf import PdfReader

        pdf = PdfReader(BytesIO(data))
        _validate_pdf(pdf)
        for page_no, page in enumerate(pdf.pages, 1):
            text = _layout_text(page)
            try:
                image_count = len(page.images)
            except Exception:
                image_count = 0
            ocr_lines = []
            if not text.strip() and image_count:
                text, ocr_lines = _ocr_page(data, page_no)
            total_chars += len(text)
            if total_chars > 2 * 1024 * 1024:
                raise ValueError("提取的文本过长，请拆分文档")
            if not text.strip():
                continue

            parent_index = len(chunks)
            chunks.append(Chunk(
                text, page_no, 0, len(text), parent_index,
                element_type="parent",
                metadata={"scope": "page", "ocr": bool(ocr_lines), "image_count": image_count},
            ))
            if pages_only:
                continue
            offset = 0
            for line in ocr_lines:
                line["start"] = offset
                line["end"] = offset + len(line["text"])
                offset = line["end"] + 1
            for child in parse_document(
                text.encode("utf-8"), "text/plain", chunk_size=chunk_size, overlap=overlap
            ):
                line_boxes = [
                    line for line in ocr_lines
                    if line["start"] < child.end and line["end"] > child.start
                ]
                chunks.append(Chunk(
                    child.text, page_no, child.start, child.end, len(chunks),
                    parent_index, "ocr_text" if ocr_lines else "text",
                    {"ocr_lines": line_boxes} if line_boxes else {},
                ))

            for table_text, start, end in _table_runs(text):
                chunks.append(Chunk(
                    text[start:end], page_no, start, end, len(chunks),
                    parent_index, "table",
                    {"rows": table_text.count("\n") + 1,
                     "columns": max(len(line.split(" | ")) for line in table_text.splitlines()),
                     "normalized_table": table_text,
                     "layout_extracted": True},
                ))

            captions = re.finditer(r"(?:图|Figure)[ \t]*\d+[.．、:：]?[^\r\n]{0,160}", text)
            for image_index, match in zip(range(image_count), captions):
                caption = match.group().rstrip()
                chunks.append(Chunk(
                    caption, page_no, match.start(), match.start() + len(caption), len(chunks),
                    parent_index, "figure_caption",
                    {"page_image_index": image_index, "geometry_available": False,
                     "association": "caption_order_heuristic"},
                ))
            if len(chunks) > _MAX_CHUNKS:
                raise ValueError("父子切片超过 2048 个，请拆分文档")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF 损坏、已加密或无法解析") from exc

    if not chunks:
        raise ValueError("未提取到文本。扫描件需要安装中文 Tesseract OCR 和 chi_sim 语言包")
    return chunks


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


# Preserve identifiers such as HR-101 and iam_admin. CJK has no explicit word separator.
_TOKEN = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[_-][a-z0-9]+)*|[^\W_]", re.UNICODE)


def _terms(text: str, *, dense: bool = False) -> Counter:
    counts = Counter()
    for token in _TOKEN.findall(_normalize(text)):
        if len(token) == 1 or not "\u3400" <= token[0] <= "\u9fff":
            counts[token] += 1
            continue
        counts.update(token[i : i + 2] for i in range(len(token) - 1))
        if dense:
            counts.update(token)
            counts.update(token[i : i + 3] for i in range(len(token) - 2))
    return counts


def terms_for_answer(text: str) -> set[str]:
    """Use the same normalized terms for choosing a sentence and retrieving its span."""
    words = set(_terms(text))
    return words.difference(
        {"什么", "怎么", "如何", "多少", "请问", "哪些", "是否", "可以", "是什", "么时", "时候"}
    )


def _hash_embedding(text: str) -> list[float]:
    """Deterministic offline feature hashing. No remote model or external data transfer."""
    vector = [0.0] * 512
    for term, count in _terms(text, dense=True).items():
        digest = hashlib.blake2b(term.encode(), digest_size=4).digest()
        slot = int.from_bytes(digest[:2], "big") % len(vector)
        weight = (1 + math.log(count)) * (0.5 if len(term) == 1 else 1.0)
        vector[slot] += weight if digest[2] & 1 else -weight
    length = math.hypot(*vector) or 1.0
    return [value / length for value in vector]


@lru_cache(maxsize=1)
def _load_bge():
    try:
        import torch
        from transformers import AutoModel, AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(BGE_MODEL, local_files_only=True)
        model = AutoModel.from_pretrained(
            BGE_MODEL, local_files_only=True, use_safetensors=True
        ).eval()
    except Exception as exc:
        raise ValueError("BGE 不可用，请安装 bge 可选依赖并缓存模型权重") from exc
    return torch, tokenizer, model


def embed_many(texts: list[str], *, model: str | None = None) -> list[list[float]]:
    selected_model = model or EMBEDDING_MODEL
    if selected_model == HASH_MODEL:
        return [_hash_embedding(text) for text in texts]
    if selected_model != BGE_MODEL:
        raise ValueError("未知的 KNOWLEDGE_EMBEDDING_MODEL")
    torch, tokenizer, model = _load_bge()
    vectors = []
    with torch.inference_mode():
        for start in range(0, len(texts), 16):
            batch = tokenizer(
                texts[start : start + 16],
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            )
            cls = model(**batch).last_hidden_state[:, 0]
            vectors.extend(torch.nn.functional.normalize(cls, dim=1).tolist())
    return vectors


def embed(text: str) -> list[float]:
    return embed_many([text])[0]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        raise ValueError("向量维度不匹配，请重新索引")
    norm = math.hypot(*a) * math.hypot(*b)
    if not math.isfinite(norm):
        raise ValueError("向量包含无效数值")
    if not norm:
        return 0.0
    return min(1.0, max(-1.0, math.fsum(x * y for x, y in zip(a, b)) / norm))


def exact_filename(query: str, filename: str) -> bool:
    """Only accept a complete filename or stem, never fuzzy metadata matches."""
    import unicodedata
    normalize = lambda text: unicodedata.normalize("NFC", text).strip().casefold()
    target, name = normalize(query), normalize(filename)
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return bool(target and name and target in {name, stem})


def rank(
    query: str,
    candidates: list[dict],
    *,
    top_k: int = 5,
    query_vector: list[float] | None = None,
) -> list[dict]:
    """Fuse BM25 and cosine ranks, then reward phrase matches and query coverage.

    Input must already be permission-filtered, even before computing IDF. A supplied
    query_vector must come from the same semantic model as all candidate embeddings.
    """
    # Metadata discovery is distinct from answering a factual question. Only
    # inspect the already authorized candidate set, and return one real chunk
    # per exact filename match. No embedding or full-text rerank is necessary.
    matched = {}
    for row in candidates:
        if exact_filename(query, row.get("filename", "")):
            matched.setdefault(row["file_id"], row)
    if matched:
        return [dict({k: v for k, v in row.items() if k != "embedding"},
                     score=1.0, lexical_score=0.0, vector_score=0.0,
                     fusion_score=0.0, filename_match=True)
                for row in list(matched.values())[:max(0, top_k)]]
    words = sorted(terms_for_answer(query))
    if not candidates or not words or top_k < 1:
        return []
    results = rank_content(
        query, candidates,
        query_vector=embed(query) if query_vector is None else query_vector,
        semantic=query_vector is not None or EMBEDDING_MODEL == BGE_MODEL,
        recall_k=max(20, 4 * top_k),
    )
    return results[:top_k]


def rank_content(
    query: str, candidates: list[dict], *, query_vector: list[float] | None,
    semantic: bool, recall_k: int, mode: str = "hybrid", rerank: bool = True,
    steps: list[dict] | None = None,
    external_scores: dict[str, float] | None = None,
) -> list[dict]:
    """Rank authorized content. Only semantic models may rescue a lexical miss."""
    started = perf_counter()

    def record(name, detail):
        nonlocal started
        now = perf_counter()
        if steps is not None:
            steps.append({"name": name, "ms": round((now - started) * 1000, 3), "detail": detail})
        started = now

    words = sorted(terms_for_answer(query))
    if not words or not candidates:
        record("候选筛选", "没有有效检索词或可检索片段")
        return []
    normalized = _normalize(query)
    # Never substitute a similar policy or ticket number for an explicit identifier.
    identifiers = {w for w in words if re.fullmatch(r"[a-z0-9]+(?:[_-][a-z0-9]+)+", w)}
    models = {w for w in words if re.fullmatch(r"[a-z]{1,6}[0-9]{2,5}[a-z]?", w)}
    models -= {"p50", "p90", "p95", "p99", "fp16", "fp32", "bf16", "int8"}
    model = next(iter(models)) if len(models) == 1 else None
    rate = re.search(r"\d+(?:\.\d+)?\s*帧/秒", query)
    rate_pattern = (re.compile(r"(?<![\d.])" + re.escape("".join(rate[0].split())))
                    if rate and "快门" in query else None)
    # Retain only query counts, not the full vocabulary of every document.
    lengths, bags, features = [], {}, {}
    supported = set()
    frequencies = Counter()
    for i, row in enumerate(candidates):
        bag = _terms(row["text"])
        lengths.append(bag.total())
        counts = {w: bag[w] for w in words if w in bag}
        frequencies.update(counts.keys())
        if model and model not in bag and model not in re.split(r"[^a-z0-9]+", row.get("filename", "").casefold()):
            continue
        if rate_pattern and not rate_pattern.search("".join(row["text"].split())):
            continue
        if not identifiers.issubset(bag):
            continue
        bags[i] = counts
        phrase = normalized in _normalize(row["text"]) and (
            bool(counts) or re.fullmatch(r"[\u3400-\u9fff]", normalized) is not None
        )
        coverage = len(counts) / len(words)
        # Filter weak evidence before RRF, which would otherwise give a lone
        # collision full rank credit even when its absolute score is tiny.
        if phrase or coverage >= 0.25 or len(counts) >= 2:
            supported.add(i)
        features[i] = (phrase, coverage)
    record("分词与条件筛选", f"{len(words)} 个检索词，{len(features)} / {len(candidates)} 段符合编号等条件")

    def ranks(scores):
        ordered = sorted(scores, key=scores.get, reverse=True)[:recall_k]
        return {i: pos for pos, i in enumerate(ordered, 1)}

    lexical, similarities = {}, {}
    lexical_ranks, vector_ranks = {}, {}
    if mode != "vector":
        average = sum(lengths) / len(lengths) or 1
        idf = {w: math.log((len(lengths) + 1) / (frequencies[w] + 0.5)) for w in words}
        for i, counts in bags.items():
            k = 1.2 * (0.25 + 0.75 * lengths[i] / average)
            lexical[i] = sum(idf[w] * count * 2.2 / (count + k) for w, count in counts.items())
        lexical_ranks = ranks({i: score for i, score in lexical.items() if i in supported})
        record("BM25 召回", f"{len(supported)} 段达到词项门槛，保留 {len(lexical_ranks)} 段")
    if mode != "keyword":
        if query_vector is None:
            raise ValueError("向量召回需要查询向量")
        eligible = {}
        for i in features:
            if external_scores is None:
                similarity = _cosine(query_vector, candidates[i]["embedding"])
            else:
                similarity = external_scores.get(candidates[i]["_id"], 0.0)
            similarities[i] = similarity
            if similarity > 0 and (i in supported or (semantic and similarity >= 0.60)):
                eligible[i] = similarity
        vector_ranks = ranks(eligible)
        record("向量召回", f"{len(eligible)} 段达到余弦相似度门槛，保留 {len(vector_ranks)} 段")

    fused = Counter()
    weight = 30.5 if mode == "hybrid" else 61.0
    for channel in (lexical_ranks, vector_ranks):
        for i, pos in channel.items():
            fused[i] += weight / (60 + pos)
    before = sorted(fused, key=fused.get, reverse=True)
    if mode == "hybrid":
        record("RRF 融合", f"两路共 {len(lexical_ranks) + len(vector_ranks)} 段，合并后 {len(fused)} 段")

    results = []
    for position, i in enumerate(before, 1):
        phrase, coverage = features[i]
        similarity = similarities.get(i, 0.0)
        fusion = fused[i]
        score = fusion
        if rerank:
            score = 0.40 * fusion + 0.30 * max(0, similarity) + 0.15 * coverage + 0.15 * phrase
        result = {k: v for k, v in candidates[i].items() if k not in ("embedding", "_id")}
        result.update(
            score=round(score, 6),
            lexical_score=round(lexical.get(i, 0.0), 6),
            vector_score=round(similarity, 6),
            fusion_score=round(fusion, 6),
        )
        if steps is not None:
            result.update(rank_before=position, lexical_rank=lexical_ranks.get(i),
                          vector_rank=vector_ranks.get(i))
        results.append(result)
    if rerank:
        results.sort(key=lambda row: row["score"], reverse=True)
    if steps is not None:
        for position, result in enumerate(results, 1):
            result["rank_after"] = position
        if rerank:
            changed = sum(row["rank_after"] != row["rank_before"] for row in results)
            record("规则重排", f"结合召回名次、相似度、覆盖率与短语匹配，{changed} 段名次变化")
        else:
            record("保留召回顺序", f"未启用重排，共 {len(results)} 段")
    return results
