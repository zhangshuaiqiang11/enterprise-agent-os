import asyncio
import socket
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from mcp.server.fastmcp import FastMCP
from packages.governance import connectors, model_gateway, workflows


def principal():
    return SimpleNamespace(user_id="u1", tenant_id="tenant", roles=("reader",), permissions=("agent:invoke",))


def mock_current(monkeypatch):
    import packages.services.user_service as service
    monkeypatch.setattr(service, "UserService", lambda db: SimpleNamespace(get_principal=AsyncMock(return_value=principal())))


def provider(url="http://127.0.0.1:12345/mcp"):
    return connectors.Provider(kind="mcp", url=url, read_only=["lookup"], tenants=["tenant"], timeout=5)


def test_connector_policy_and_schema():
    p = provider()
    row = SimpleNamespace(tenant_id="tenant", enabled=True, definition={"owner":"u2","users":[],"roles":["reader"]})
    assert connectors.allowed(row, principal())
    row.tenant_id = "other"
    assert not connectors.allowed(row, principal())
    with pytest.raises(ValueError):
        provider("http://example.com/mcp")
    with pytest.raises(ValueError):
        connectors.validate_schema({"type":"object", "properties":{"x":{"$ref":"https://example.com/schema"}}})
    connectors.validate_schema({"type":"object","properties":{"x":{"type":"string"}}})
    assert connectors.digest(p, "lookup", {"type":"object"}) != connectors.digest(p, "lookup", {"type":"object","required":["x"]})


@pytest.mark.integration
async def test_real_mcp_discovery_and_call(monkeypatch):
    import uvicorn
    mock_current(monkeypatch)
    server = FastMCP("test", streamable_http_path="/mcp")

    state = {"fail": False}

    @server.tool()
    def lookup(query: str) -> str:
        if state["fail"]:
            raise RuntimeError("controlled test fault")
        return "result:" + query

    @server.tool()
    def forbidden() -> str:
        return "hidden"

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    host = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), log_level="error"))
    task = asyncio.create_task(host.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if host.started:
                break
            await asyncio.sleep(.05)
        assert host.started
        p = provider(f"http://127.0.0.1:{port}/mcp")
        items = await connectors.discover(p)
        assert [x["name"] for x in items] == ["lookup"]
        item = items[0]
        row = SimpleNamespace(capability="lookup", digest=connectors.digest(p,"lookup",item["schema"]),
                              definition={"schema":item["schema"]})
        monkeypatch.setattr(connectors, "get_allowed", AsyncMock(return_value=(row,p)))
        data = await connectors.call(None, principal(), "id", {"query":"hello"}, row.digest)
        assert "result:hello" in str(data)
        state["fail"] = True
        with pytest.raises(HTTPException) as fault:
            await connectors.call(None, principal(), "id", {"query":"hello"}, row.digest)
        assert fault.value.status_code == 503
        state["fail"] = False
        assert "result:hello" in str(await connectors.call(None, principal(), "id", {"query":"hello"}, row.digest))
        with pytest.raises(HTTPException) as err:
            await connectors.call(None, principal(), "id", {"query":42}, row.digest)
        assert err.value.status_code == 422
    finally:
        host.should_exit = True
        await task
        sock.close()


def test_dag_rejects_cycle_and_unknown_dependency():
    def task(id, deps):
        return workflows.Task(id=id, capability_id="a"*32, arguments={}, dependencies=deps)
    with pytest.raises(HTTPException):
        workflows.layers(workflows.Plan(tasks=[task("a",["b"]),task("b",["a"])]))
    with pytest.raises(HTTPException):
        workflows.layers(workflows.Plan(tasks=[task("a",["missing"])]))
    assert len(workflows.layers(workflows.Plan(tasks=[task("a",[]),task("b",["a"])]))) == 2


@pytest.mark.fault
async def test_resume_reuses_checkpoint_and_skips_failed_dependencies(monkeypatch):
    @asynccontextmanager
    async def session():
        yield None
    monkeypatch.setattr(workflows, "SessionLocal", session)
    monkeypatch.setattr(workflows, "UserService", lambda db: SimpleNamespace(get_principal=AsyncMock(return_value=principal())))
    call = AsyncMock(side_effect=HTTPException(503, "upstream"))
    monkeypatch.setattr(connectors, "call", call)
    writes = []
    async def save(rid, token, checks, status="running"):
        writes.append((dict(checks), status))
        return True
    monkeypatch.setattr(workflows, "checkpoint", save)
    tasks = [{"id":n,"capability_id":"a"*32,"arguments":{},"dependencies":d}
             for n,d in [("a",[]),("b",["a"]),("c",["b"])]]
    await workflows.process(("run","lease","tenant","u1",{"tasks":tasks,"pins":{n:"d" for n in "abc"}},
                             {"a":{"status":"completed","result":{"ok":True}}}))
    assert call.await_count == 1
    assert writes[-1][1] == "failed"
    assert writes[-1][0]["b"]["status"] == "failed"
    assert writes[-1][0]["c"]["status"] == "skipped"


async def test_lost_lease_stops_work(monkeypatch):
    @asynccontextmanager
    async def session():
        yield None
    monkeypatch.setattr(workflows, "SessionLocal", session)
    monkeypatch.setattr(workflows, "UserService", lambda db: SimpleNamespace(get_principal=AsyncMock(return_value=principal())))
    call = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(connectors, "call", call)
    monkeypatch.setattr(workflows, "checkpoint", AsyncMock(return_value=False))
    tasks = [{"id":n,"capability_id":"a"*32,"arguments":{},"dependencies":d}
             for n,d in [("a",[]),("b",["a"])]]
    await workflows.process(("run","lease","tenant","u1",{"tasks":tasks,"pins":{"a":"d","b":"d"}},{}))
    assert call.await_count == 0


def test_model_budget_and_modalities(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_POLICIES", '{"fast":{"model":"m","modalities":["text"],"tenants":["tenant"],'
        '"input_micro_usd_per_million":1000000,"output_micro_usd_per_million":2000000,"daily_micro_usd":10000}}')
    policy = model_gateway.policies()["fast"]
    assert model_gateway.cost(policy, 10, 5) == 20
    assert model_gateway.key_prefix("tenant","fast") != model_gateway.key_prefix("other","fast")
    with pytest.raises(HTTPException):
        model_gateway.validate_content("hello", ["https://example.com/image.png"])


async def test_planner_rejects_unselected_capability(monkeypatch):
    @asynccontextmanager
    async def session():
        yield None
    monkeypatch.setattr(workflows, "SessionLocal", session)
    row = SimpleNamespace(provider="test", capability="lookup",
                          definition={"description":"lookup","schema":{"type":"object"}})
    monkeypatch.setattr(connectors, "get_allowed", AsyncMock(return_value=(row,None)))
    monkeypatch.setattr(model_gateway, "generate", AsyncMock(return_value={
        "answer":'{"tasks":[{"id":"a","capability_id":"' + "b"*32 + '","arguments":{},"dependencies":[]}]}'}))
    with pytest.raises(HTTPException) as err:
        await workflows.semantic_plan(principal(), "lookup", ["a"*32])
    assert err.value.status_code == 422


@pytest.mark.fault
async def test_budget_service_failure_fails_closed(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_POLICIES", '{"fast":{"model":"m","modalities":["text"],"tenants":["tenant"],'
        '"input_micro_usd_per_million":1,"output_micro_usd_per_million":1,"daily_micro_usd":10000}}')
    monkeypatch.setenv("AGENT_LLM_BASE_URL", "http://localhost:1")
    monkeypatch.setenv("AGENT_LLM_API_KEY", "test")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:1")
    def fail(*args, **kwargs):
        raise ConnectionError()
    monkeypatch.setattr(model_gateway.redis, "from_url", fail)
    with pytest.raises(HTTPException) as err:
        await model_gateway.generate(principal(), "hello")
    assert err.value.status_code == 503


@pytest.mark.fault
async def test_mcp_upstream_failure_is_reported(monkeypatch):
    p = provider()
    row = SimpleNamespace(capability="lookup", digest="d", definition={"schema":{"type":"object"}})
    monkeypatch.setattr(connectors, "get_allowed", AsyncMock(return_value=(row,p)))
    monkeypatch.setattr(connectors, "discover", AsyncMock(side_effect=TimeoutError()))
    with pytest.raises(HTTPException) as err:
        await connectors.call(None, principal(), "id", {})
    assert err.value.status_code == 503


async def test_a2a_discovery_and_rpc(monkeypatch):
    mock_current(monkeypatch)
    p = connectors.Provider(kind="a2a", url="https://agent.example/rpc",
        card_url="https://agent.example/card", read_only=["lookup"], tenants=["tenant"])
    async def response(http, method, url, **kwargs):
        if method == "GET":
            return {"skills":[{"id":"lookup","description":"search"},{"id":"write"}]}
        assert kwargs["json"]["method"] == "message/send"
        assert kwargs["json"]["params"]["message"]["parts"][0]["text"] == "hello"
        return {"result":{"kind":"message","parts":[{"kind":"text","text":"world"}]}}
    monkeypatch.setattr(connectors, "bounded_json", response)
    items = await connectors.discover(p)
    assert [x["name"] for x in items] == ["lookup"]
    row = SimpleNamespace(capability="lookup", digest=connectors.digest(p,"lookup",items[0]["schema"]),
                          definition={"schema":items[0]["schema"]})
    monkeypatch.setattr(connectors, "get_allowed", AsyncMock(return_value=(row,p)))
    result = await connectors.call(None, principal(), "id", {"text":"hello"})
    assert result["parts"][0]["text"] == "world"


def test_drill_rejects_unapproved_remote(monkeypatch):
    from scripts.platform_drill import target_url
    monkeypatch.delenv("PLATFORM_DRILL_ALLOWED_HOSTS", raising=False)
    assert target_url("http://127.0.0.1:18011", "") == "http://127.0.0.1:18011"
    with pytest.raises(ValueError):
        target_url("https://production.example", "production.example")
    monkeypatch.setenv("PLATFORM_DRILL_ALLOWED_HOSTS", "staging.example")
    assert target_url("https://staging.example", "staging.example") == "https://staging.example"
