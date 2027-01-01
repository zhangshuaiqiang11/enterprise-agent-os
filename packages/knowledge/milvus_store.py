"""Milvus REST v2 adapter. PostgreSQL remains the authority for access and publication."""
import json
import os
import re
import time
from uuid import NAMESPACE_URL, uuid5

import httpx

DEFAULT_CONFIG = {"database": "default", "index_type": "HNSW", "m": 16,
                  "ef_construction": 200, "ef": 64}


class MilvusUnavailable(ValueError):
    pass


def configured():
    return bool(os.getenv("KB_MILVUS_URI", "").strip())


def passage_id(revision_id, position):
    return uuid5(NAMESPACE_URL, f"enterprise-agent-os:kb:{revision_id}:{position}").hex


def collection_name(library_id):
    if not re.fullmatch(r"[a-f0-9]{32}", library_id):
        raise ValueError("知识库编号格式无效")
    return "kb_" + library_id


class MilvusStore:
    def __init__(self, library_id, config):
        self.name = collection_name(library_id)
        self.config = {**DEFAULT_CONFIG, **config}
        self.uri = os.getenv("KB_MILVUS_URI", "").strip().rstrip("/")
        self.token = os.getenv("KB_MILVUS_TOKEN", "").strip()
        if not self.uri:
            raise MilvusUnavailable("Milvus 服务尚未配置，请设置 KB_MILVUS_URI")

    def call(self, path, payload):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        body = {"dbName": self.config["database"], **payload}
        try:
            response = httpx.post(self.uri + "/v2/vectordb/" + path, json=body,
                                  headers=headers, timeout=30, trust_env=False)
            response.raise_for_status()
            result = response.json()
            if result.get("code") != 0:
                raise MilvusUnavailable("Milvus 拒绝操作，请检查数据库、权限与索引配置")
            return result.get("data", {})
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            if isinstance(exc, MilvusUnavailable):
                raise
            raise MilvusUnavailable("Milvus 连接失败，请检查服务地址、网络与授权") from None

    def test(self):
        self.call("collections/list", {})
        return True

    def ensure(self, dimension):
        payload = {"collectionName": self.name}
        exists = self.call("collections/has", payload)
        if not exists.get("has"):
            fields = [
                {"fieldName": "id", "dataType": "VarChar", "isPrimary": True,
                 "elementTypeParams": {"max_length": 64}},
                {"fieldName": "tenant_id", "dataType": "VarChar", "elementTypeParams": {"max_length": 256}},
                {"fieldName": "revision_id", "dataType": "VarChar", "elementTypeParams": {"max_length": 64}},
                {"fieldName": "vector", "dataType": "FloatVector", "elementTypeParams": {"dim": dimension}},
            ]
            index = {"fieldName": "vector", "indexName": "vector_index", "metricType": "COSINE",
                     "indexType": self.config["index_type"]}
            if self.config["index_type"] == "HNSW":
                index["params"] = {"M": self.config["m"], "efConstruction": self.config["ef_construction"]}
            try:
                self.call("collections/create", {**payload, "schema": {"autoID": False, "fields": fields},
                                                 "indexParams": [index]})
            except MilvusUnavailable:
                # A concurrent worker may have created this collection.
                if not self.call("collections/has", payload).get("has"):
                    raise
        # Existing collections must match the embedding dimension and metric.
        description = self.call("collections/describe", payload)
        fields = description.get("fields", [])
        vector_field = next((f for f in fields if f.get("name", f.get("fieldName")) == "vector"), {})
        params = vector_field.get("params", vector_field.get("elementTypeParams", {}))
        if isinstance(params, list):
            params = {p.get("key"): p.get("value") for p in params}
        if str(params.get("dim", "")) != str(dimension):
            raise MilvusUnavailable("Milvus 集合维度与嵌入模型不一致，请检查索引")
        self.call("collections/load", payload)
        for _ in range(60):
            if self.call("collections/get_load_state", payload).get("loadState") == "LoadStateLoaded":
                return
            time.sleep(1)
        raise MilvusUnavailable("Milvus 集合加载超时，请稍后重试")

    def upsert(self, tenant_id, revision_id, rows):
        self.ensure(len(rows[0]["vector"]))
        for start in range(0, len(rows), 128):
            data = [{"id": passage_id(revision_id, row["index"]), "tenant_id": tenant_id,
                     "revision_id": revision_id, "vector": row["vector"]}
                    for row in rows[start:start + 128]]
            self.call("entities/upsert", {"collectionName": self.name, "data": data})

    def search(self, tenant_id, revision_ids, vector, limit):
        if not revision_ids:
            return {}
        # Only database-authorized, published revision IDs enter this filter.
        if any(not re.fullmatch(r"[a-f0-9]{32}", value) for value in revision_ids):
            raise ValueError("文档版本编号格式无效")
        expr = "tenant_id == " + json.dumps(tenant_id, ensure_ascii=False) + " and revision_id in " + json.dumps(list(revision_ids))
        params = {"ef": max(limit, self.config["ef"])} if self.config["index_type"] == "HNSW" else {}
        data = self.call("entities/search", {"collectionName": self.name, "data": [vector],
                         "annsField": "vector", "filter": expr, "limit": limit,
                         "searchParams": {"metricType": "COSINE", "params": params},
                         "consistencyLevel": "Strong"})
        return {str(row["id"]): float(row["distance"]) for row in data}
