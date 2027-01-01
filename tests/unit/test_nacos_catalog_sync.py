import json
import httpx
import pytest
from packages.registry.catalog_sync import publish


async def test_publish_is_content_addressed_and_verified(monkeypatch):
    monkeypatch.setenv("NACOS_BASE_URL", "http://nacos.test")
    monkeypatch.setenv("NACOS_USERNAME", "test")
    monkeypatch.setenv("NACOS_PASSWORD", "test")
    state = {}
    writes = []
    def handler(request):
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"accessToken": "test-token"})
        if request.method == "GET":
            if not state:
                return httpx.Response(404)
            return httpx.Response(200, json={"code": 0, "data": {"content": state["content"]}})
        from urllib.parse import parse_qs
        form = parse_qs(request.content.decode())
        state["content"] = form["content"][0]
        writes.append(form["dataId"][0])
        return httpx.Response(200, json={"code": 0, "data": True})
    payload = {"tenant_ref": "abc", "agents": [], "connectors": [], "skills": []}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        first = await publish(payload, client)
        assert await publish(payload, client) == first
        assert len(writes) == 1 and json.loads(state["content"]) == payload
        state["content"] = "conflict"
        with pytest.raises(RuntimeError, match="冲突"):
            await publish(payload, client)
