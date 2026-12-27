import pytest

from packages.knowledge import graph

pytestmark = pytest.mark.unit


def test_http_rows_are_decoded_and_visibility_precedes_limit(monkeypatch):
    def execute(statements):
        query, = statements
        assert query["statement"].index("c.id IN $allowed_ids") < query["statement"].index("LIMIT")
        assert query["parameters"]["tenant_id"] == "tenant"
        assert query["parameters"]["allowed_ids"] == ["abc"]
        return [{"columns": ["id", "overlap"], "data": [{"row": ["abc", 2], "meta": [None, None]}]}]

    monkeypatch.setattr(graph, "configured", lambda: True)
    monkeypatch.setattr(graph, "_execute", execute)
    assert graph.retrieve_ids("tenant", "相机防抖", allowed_ids=["abc"]) == ["abc"]
    assert graph.retrieve_ids("tenant", "相机防抖", allowed_ids=[]) == []


def test_graph_disabled_never_contacts_remote(monkeypatch):
    monkeypatch.delenv("NEO4J_URI", raising=False)
    assert graph.retrieve_ids("tenant", "相机防抖", allowed_ids=["abc"]) == []
    assert graph.check()["status"] == "disabled"
