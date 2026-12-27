"""Opt in with RAG_TEST_NEO4J=1 and a dedicated Neo4j HTTP configuration."""

import os
from uuid import uuid4

import pytest

from packages.knowledge import graph


@pytest.mark.integration
@pytest.mark.skipif(os.getenv("RAG_TEST_NEO4J") != "1", reason="requires a local Neo4j test instance")
def test_neo4j_scoped_graph_replacement_and_acl():
    tenant = f"rag-test-{uuid4().hex}"

    def index(source, version):
        prefix = f"{tenant}-{source}-{version}"
        return graph.upsert_chunks(
            tenant_id=tenant, source_id=source, file_id="manual", version=version,
            sha256="a" * 64, rows=[
                {"id": prefix, "text": "摄影参数", "page": 1, "position": 0,
                 "element_type": "parent"},
                {"id": prefix + "-child", "parent_id": prefix, "text": "相机防抖流程",
                 "page": 1, "position": 1},
            ],
        )

    def scoped(statement):
        return graph._execute([{"statement": statement, "parameters": {"tenant": tenant}}])[0]["data"]

    def query(ids):
        return graph.retrieve_ids(tenant, "相机防抖流程", allowed_ids=ids, limit=1)

    try:
        assert graph.check()["status"] == "ready"
        assert index("a", 1) == {"status": "indexed", "chunks": 2}
        assert index("b", 1)["chunks"] == 2
        first, second, other = [tenant + suffix for suffix in ("-a-1-child", "-a-2-child", "-b-1-child")]
        assert query([other]) == [other]
        assert query([first]) == [first]
        assert not graph.retrieve_ids(tenant + "-other", "相机防抖流程", allowed_ids=[first])
        assert index("a", 2)["chunks"] == 2
        assert index("a", 2)["chunks"] == 2
        assert index("a", 1)["status"] == "superseded"
        assert query([first]) == []
        assert query([second]) == [second]
        assert query([other]) == [other]
        rows = scoped("MATCH (d:KBDocument {tenant_id:$tenant})-[:HAS_CHUNK]->(c:KBChunk)"
                      "-[:CHILD_OF]->(p:KBChunk)<-[:HAS_CHUNK]-(d) RETURN count(c)")
        assert rows[0]["row"] == [2]
    finally:
        scoped("MATCH (n {tenant_id:$tenant}) DETACH DELETE n")
        assert scoped("MATCH (n {tenant_id:$tenant}) RETURN count(n)")[0]["row"] == [0]
