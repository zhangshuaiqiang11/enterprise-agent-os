from types import SimpleNamespace

import pytest

from packages.knowledge import qwen_embedding


def test_qwen_embedding_requires_configuration_and_validates_response(monkeypatch):
    monkeypatch.delenv("KB_EMBEDDING_BASE_URL", raising=False)
    monkeypatch.delenv("KB_EMBEDDING_API_KEY", raising=False)
    with pytest.raises(ValueError, match="配置"):
        qwen_embedding.embed(["合同"])
    monkeypatch.setenv("KB_EMBEDDING_BASE_URL", "http://test/v1")
    monkeypatch.setenv("KB_EMBEDDING_API_KEY", "test")
    calls = []

    class Client:
        def __init__(self, **kwargs):
            self.embeddings = self
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(data=[SimpleNamespace(index=i, embedding=[0.1] * 1024)
                                         for i in reversed(range(len(kwargs["input"])))])

    monkeypatch.setattr("openai.OpenAI", Client)
    vectors, _ = qwen_embedding.embed(["合同", "报价"])
    assert len(vectors) == 2 and len(vectors[0]) == 1024
    assert calls[0]["model"] == "text-embedding-v4" and calls[0]["dimensions"] == 1024
    monkeypatch.setattr(Client, "create", lambda self, **kwargs: SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[float("nan")])]))
    with pytest.raises(ValueError, match="调用失败"):
        qwen_embedding.embed(["合同"])
