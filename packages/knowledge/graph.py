"""Tenant-scoped Neo4j evidence graph over Neo4j's authenticated HTTP endpoint."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

import httpx

from packages.knowledge.retrieval import terms_for_answer


def configured() -> bool:
    return bool(os.getenv("NEO4J_URI"))


def _execute(statements: list[dict]) -> list[dict]:
    base = os.getenv("NEO4J_URI", "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("NEO4J_URI must use the Neo4j HTTP or HTTPS endpoint")
    database = quote(os.getenv("NEO4J_DATABASE", "neo4j"), safe="")
    uri = f"{base}/db/{database}/tx/commit"
    response = httpx.post(
        uri,
        json={"statements": statements},
        auth=(os.getenv("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
        timeout=httpx.Timeout(20.0, connect=3.0),
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("errors"):
        raise RuntimeError("Neo4j transaction was rejected")
    return payload.get("results", [])


def _entities(text: str) -> list[str]:
    # CJK bigrams and stable identifiers provide a deterministic first graph layer.
    return sorted(terms_for_answer(text))[:24]


def upsert_chunks(
    *,
    tenant_id: str,
    source_id: str,
    file_id: str,
    version: int,
    sha256: str,
    rows: list[dict[str, Any]],
) -> dict:
    if not configured():
        return {"status": "disabled", "chunks": 0}
    graph_rows = [
        {
            "id": row["id"],
            "page": row["page"],
            "position": row["position"],
            "element_type": row.get("element_type", "text"),
            "parent_id": row.get("parent_id"),
            "entities": _entities(row["text"]),
        }
        for row in rows
    ]
    # Neo4j does not allow schema changes and data changes in one transaction.
    _execute([
        {"statement": "CREATE CONSTRAINT kb_document_scope IF NOT EXISTS FOR (d:KBDocument) REQUIRE (d.tenant_id, d.source_id, d.file_id) IS UNIQUE"},
        {"statement": "CREATE CONSTRAINT kb_chunk_scope IF NOT EXISTS FOR (c:KBChunk) REQUIRE (c.tenant_id, c.id) IS UNIQUE"},
        {"statement": "CREATE INDEX kb_entity_tenant_name IF NOT EXISTS FOR (e:KBEntity) ON (e.tenant_id, e.name)"},
    ])
    scope = {"tenant_id": tenant_id, "source_id": source_id, "file_id": file_id}
    # Serialize updates on the scoped document. An older background request must
    # never replace the chunks of a newer publication that finished indexing first.
    result = _execute([{
        "statement": """
            MERGE (d:KBDocument {tenant_id:$tenant_id, source_id:$source_id, file_id:$file_id})
            SET d.updated_at=datetime()
            WITH d WHERE d.version IS NULL OR d.version <= $version
            SET d.version=$version, d.sha256=$sha256
            WITH d
            OPTIONAL MATCH (old:KBChunk {tenant_id:$tenant_id, source_id:$source_id,
                                          file_id:$file_id})
            DETACH DELETE old
            WITH DISTINCT d
            UNWIND $rows AS row
            CREATE (c:KBChunk {tenant_id:$tenant_id, source_id:$source_id, file_id:$file_id,
                               id:row.id, version:$version, sha256:$sha256, page:row.page,
                               position:row.position, element_type:row.element_type})
            CREATE (d)-[:HAS_CHUNK]->(c)
            FOREACH (name IN row.entities |
                MERGE (e:KBEntity {tenant_id:$tenant_id, name:name})
                MERGE (c)-[:MENTIONS]->(e)
            )
            WITH collect({id:row.id, parent:row.parent_id}) AS children
            UNWIND children AS child
            MATCH (c:KBChunk {tenant_id:$tenant_id, id:child.id})
            OPTIONAL MATCH (p:KBChunk {tenant_id:$tenant_id, id:child.parent,
                                        source_id:$source_id, file_id:$file_id})
            FOREACH (_ IN CASE WHEN p IS NULL THEN [] ELSE [1] END |
                MERGE (c)-[:CHILD_OF]->(p)
            )
            RETURN count(c)
        """,
        "parameters": {**scope, "version": version, "sha256": sha256, "rows": graph_rows},
        "resultDataContents": ["row"],
    }])
    count = result[0]["data"][0]["row"][0]
    if not count:
        return {"status": "superseded", "chunks": 0}
    return {"status": "indexed", "chunks": count}


def retrieve_ids(tenant_id: str, query: str, *, allowed_ids: list[str], limit: int = 40) -> list[str]:
    if not configured() or not allowed_ids:
        return []
    terms = sorted(terms_for_answer(query))[:32]
    if not terms:
        return []
    results = _execute([{
        "statement": """
            MATCH (e:KBEntity {tenant_id:$tenant_id})<-[:MENTIONS]-
                  (c:KBChunk {tenant_id:$tenant_id})
            WHERE e.name IN $terms AND c.id IN $allowed_ids
            RETURN c.id AS id, count(DISTINCT e.name) AS overlap
            ORDER BY overlap DESC, id
            LIMIT $limit
        """,
        "parameters": {"tenant_id": tenant_id, "terms": terms, "limit": limit,
                       "allowed_ids": allowed_ids},
        "resultDataContents": ["row"],
    }])
    return [item["row"][0] for item in results[0]["data"]]


def check() -> dict:
    if not configured():
        return {"configured": False, "status": "disabled"}
    _execute([{"statement": "RETURN 1", "resultDataContents": []}])
    return {"configured": True, "status": "ready"}
