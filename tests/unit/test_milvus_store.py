import json

import httpx
import pytest

from packages.knowledge import milvus_store, pipeline

pytestmark = pytest.mark.unit
LIB = "a" * 32
REV = "b" * 32


def test_milvus_create_upsert_and_authorized_search(monkeypatch):
    monkeypatch.setenv("KB_MILVUS_URI", "http://milvus.test:19530")
    monkeypatch.setenv("KB_MILVUS_TOKEN", "test-token")
    calls = []
    exists = False
    def post(url, *, json, headers, **kwargs):
        nonlocal exists
        calls.append((url, json))
        assert headers["Authorization"] == "Bearer test-token"
        path = url.split("/v2/vectordb/")[1]
        data = {}
        if path == "collections/has":
            data = {"has": exists}
        elif path == "collections/create":
            exists = True
            assert json["schema"]["fields"][-1]["elementTypeParams"]["dim"] == 2
            assert json["indexParams"][0]["indexType"] == "HNSW"
        elif path == "collections/describe":
            data = {"fields": [{"name": "vector", "params": [{"key": "dim", "value": "2"}]}]}
        elif path == "collections/get_load_state":
            data = {"loadState": "LoadStateLoaded"}
        elif path == "entities/search":
            assert 'tenant_id == "tenant"' in json["filter"] and REV in json["filter"]
            assert json["searchParams"]["metricType"] == "COSINE"
            data = [{"id": milvus_store.passage_id(REV, 0), "distance": .9}]
        return httpx.Response(200, json={"code": 0, "data": data}, request=httpx.Request("POST", url))
    monkeypatch.setattr(milvus_store.httpx, "post", post)
    store = milvus_store.MilvusStore(LIB, {})
    store.upsert("tenant", REV, [{"index": 0, "vector": [1, 0]}])
    scores = store.search("tenant", [REV], [1, 0], 5)
    assert scores == {milvus_store.passage_id(REV, 0): .9}
    assert any(url.endswith("entities/upsert") for url, _ in calls)
    with pytest.raises(ValueError):
        store.search("tenant", ['bad"] or true'], [1, 0], 5)


def test_milvus_failure_is_visible_and_does_not_leak_token(monkeypatch):
    monkeypatch.setenv("KB_MILVUS_URI", "http://milvus.test")
    monkeypatch.setenv("KB_MILVUS_TOKEN", "secret")
    monkeypatch.setattr(milvus_store.httpx, "post", lambda *a, **k: httpx.Response(
        200, json={"code": 65535, "message": "secret"}, request=httpx.Request("POST", a[0])))
    with pytest.raises(milvus_store.MilvusUnavailable) as error:
        milvus_store.MilvusStore(LIB, {}).test()
    assert "secret" not in str(error.value)


def test_remote_scores_cannot_add_unapproved_passages(monkeypatch):
    monkeypatch.setattr(pipeline, "_embed", lambda texts, model: ([[1, 0]], "test"))
    rows = [dict(document_id="doc", filename="a", version=1, index=0, page=1,
                 text="报销规则", original="报销规则", passage_id="allowed")]
    result = pipeline.search("报销", rows, "BAAI/bge-small-zh-v1.5", 1, 2, "vector", True,
                             lambda vector, limit: {"other": 1, "allowed": .9})
    assert len(result["hits"]) == 1
    assert result["hits"][0]["vector_score"] == .9
    assert "_id" not in result["hits"][0]
