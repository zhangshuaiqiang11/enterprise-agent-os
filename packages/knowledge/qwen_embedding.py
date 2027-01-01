"""Explicitly configured OpenAI-compatible Qwen text embedding endpoint."""
import math
import os

from .retrieval import QWEN_MODEL

DIMENSIONS = 1024


def configured():
    return bool(os.getenv("KB_EMBEDDING_BASE_URL") and os.getenv("KB_EMBEDDING_API_KEY"))


def embed(texts):
    from openai import OpenAI

    if not configured():
        raise ValueError("请先配置千问 Embedding 网关地址和密钥")
    vectors = []
    try:
        with OpenAI(base_url=os.environ["KB_EMBEDDING_BASE_URL"],
                    api_key=os.environ["KB_EMBEDDING_API_KEY"], timeout=45, max_retries=0) as client:
            for start in range(0, len(texts), 16):
                batch = texts[start:start + 16]
                result = client.embeddings.create(model=QWEN_MODEL, input=batch, dimensions=DIMENSIONS)
                items = sorted(result.data, key=lambda item: item.index)
                if [item.index for item in items] != list(range(len(batch))):
                    raise ValueError("向量返回顺序无效")
                for item in items:
                    if len(item.embedding) != DIMENSIONS or not all(map(math.isfinite, item.embedding)):
                        raise ValueError("向量维度或数值无效")
                    vectors.append(item.embedding)
    except Exception:
        raise ValueError("千问 Embedding 调用失败，请检查网关授权、模型及向量维度") from None
    return vectors, "千问网关 · 1024 维"
