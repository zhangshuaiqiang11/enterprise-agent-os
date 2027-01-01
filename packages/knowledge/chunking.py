"""Page-local chunking. Offsets refer to the cleaned page, in Unicode characters."""
import math
import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    context: str | None = None


_SENTENCE = re.compile(r"[^。！？!?；;\n]+?(?:[。！？!?；;]+|(?<=\.)\s+|\n+|$)|[。！？!?；;\n]+")
_RULE = re.compile(r"[^\n]+(?:\n+|$)|\n+")


def units(text, pattern):
    return [(m.start(), m.end()) for m in pattern.finditer(text) if m.group().strip()]


def windows(text, size, overlap, start=0, end=None):
    end = len(text) if end is None else end
    while start < end:
        stop = min(start + size, end)
        if stop < end:
            lower = start + max(size // 2, overlap + size // 4)
            boundary = max((m.end() for m in _SENTENCE.finditer(text, lower, stop)), default=stop)
            stop = max(start + 1, boundary)
        yield Span(start, stop)
        if stop == end:
            break
        start = max(start + 1, stop - overlap)


def grouped(text, pieces, size, overlap, similarity=None):
    start = end = None
    previous = None
    first = 0
    for index, (a, b) in enumerate(pieces):
        if b - a > size:
            if start is not None:
                yield Span(start, end)
                start = end = None
            yield from windows(text, size, overlap, a, b)
            previous = None
            continue
        boundary = (start is not None and (b - start > size or
                    (similarity is not None and previous is not None and similarity(previous, index) < .72)))
        if boundary:
            yield Span(start, end)
            # Keep complete units where they fit within the overlap budget.
            carry = index
            while (carry > first + 1 and a - pieces[carry - 1][0] <= overlap
                   and b - pieces[carry - 1][0] <= size):
                carry -= 1
            start = pieces[carry][0]
            first = carry
        if start is None:
            start = a
            first = index
        end = b
        previous = index
    if start is not None:
        yield Span(start, end)


@lru_cache(maxsize=1)
def token_encoding():
    # tiktoken's vocabulary must be pre-cached in offline installations.
    try:
        import tiktoken
        url = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
        cache = Path(os.getenv("TIKTOKEN_CACHE_DIR") or os.getenv("DATA_GYM_CACHE_DIR")
                     or Path(tempfile.gettempdir()) / "data-gym-cache")
        if not (cache / hashlib.sha1(url.encode()).hexdigest()).is_file():
            raise ValueError("token vocabulary is not cached")
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        raise ValueError("固定 Token 切分需要安装 tiktoken 并预先缓存 cl100k_base") from None


def token_spans(text, size, overlap):
    encoding = token_encoding()
    tokens = encoding.encode(text, disallowed_special=())
    raw = text.encode()
    characters = {0: 0}
    byte_offset = 0
    for i, char in enumerate(text, 1):
        byte_offset += len(char.encode())
        characters[byte_offset] = i
    offsets = [0]
    for token in tokens:
        offsets.append(offsets[-1] + len(encoding.decode_single_token_bytes(token)))
    # A token can end in the middle of a UTF-8 character.
    def valid(i):
        return offsets[i] == len(raw) or raw[offsets[i]] & 0xC0 != 0x80
    start = 0
    while start < len(tokens):
        stop = min(start + size, len(tokens))
        while stop > start and not valid(stop):
            stop -= 1
        if stop == start:
            raise ValueError("Token 边界无法对齐 UTF-8 字符")
        yield Span(characters[offsets[start]], characters[offsets[stop]])
        if stop == len(tokens):
            break
        start = max(start + 1, stop - overlap)
        while start < stop and not valid(start):
            start += 1


def split(text, strategy, size, overlap, embed=None):
    if strategy == "fixed_token":
        yield from token_spans(text, size, overlap)
    elif strategy == "sentence":
        for a, b in units(text, _SENTENCE):
            yield from windows(text, size, 0, a, b)
    elif strategy == "rule":
        yield from grouped(text, units(text, _RULE), size, overlap)
    elif strategy == "parent_child":
        # Parents never cross pages. Children are sentence-aware search units.
        for parent in grouped(text, units(text, _SENTENCE), min(4500, size * 3), 0):
            context = text[parent.start:parent.end]
            pieces = [(parent.start + a, parent.start + b)
                      for a, b in units(context, _SENTENCE)]
            for child in grouped(text, pieces, size, overlap):
                yield Span(child.start, child.end, context)
    elif strategy == "semantic":
        pieces = units(text, _SENTENCE)
        if len(pieces) > 4096:
            raise ValueError("语义切分句子超过 4096 个，请拆分文档")
        vectors = []
        for i in range(0, len(pieces), 64):
            vectors.extend(embed([text[a:b] for a, b in pieces[i:i + 64]]))
        if len(vectors) != len(pieces):
            raise ValueError("语义切分向量数量不匹配")
        def similarity(a, b):
            x, y = vectors[a], vectors[b]
            denom = math.sqrt(sum(v*v for v in x) * sum(v*v for v in y))
            return sum(v*w for v, w in zip(x, y, strict=True)) / denom if denom else 0
        yield from grouped(text, pieces, size, overlap, similarity)
    else:
        raise ValueError("不支持的切分策略")
