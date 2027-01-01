from types import SimpleNamespace
from unittest.mock import AsyncMock
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException
from packages.governance import workflows, connectors, quality
from packages.governance.fixture_safety import check_fixture
from packages.governance import team_planner


def task(name, deps=(), bindings=None):
    return workflows.Task(id=name, capability_id=name * 32, arguments={},
                          dependencies=list(deps), bindings=bindings or {})


def test_binding_pointer_and_bounds():
    t = task("b", ["a"], {"query":{"node":"a", "pointer":"/a~1b/0/~0key"}})
    assert workflows.resolve_arguments(t, {"a":{"status":"completed", "result":{"a/b":[{"~key":"ok"}]}}}) == {"query":"ok"}
    with pytest.raises(ValueError):
        workflows.resolve_arguments(t, {"a":{"status":"failed"}})
    with pytest.raises(ValueError):
        workflows.resolve_arguments(t, {"a":{"status":"completed", "result":{}}})
    with pytest.raises(ValueError):
        workflows.resolve_arguments(task("b", [], {"query":{"node":"a", "pointer":""}}), {})
    with pytest.raises(ValueError):
        task("b", ["a"], {"query":{"node":"a", "pointer":"/bad~2"}})


async def test_binding_cannot_cross_provider(monkeypatch):
    async def allowed(db, rid, user, expected=None):
        name = rid[0]
        return SimpleNamespace(provider=name, capability="lookup", digest=name, definition={"schema":{
            "type":"object", "properties":{"query":{"type":"string"}}, "additionalProperties":False}}), SimpleNamespace(internal_agent=None)
    monkeypatch.setattr(connectors, "get_allowed", allowed)
    p = workflows.Plan(tasks=[task("a"), task("b", ["a"], {"query":{"node":"a", "pointer":""}})])
    with pytest.raises(HTTPException) as error:
        await workflows.pin(None, None, p)
    assert error.value.status_code == 403


def comparison(key, passed=True):
    return SimpleNamespace(data={"case_key":key, "rows":[
        {"version":2, "status":"completed", "checks":{"total":2, "matched":2 if passed else 1}},
        {"version":1, "status":"completed", "checks":{"total":2, "matched":1}}]})


def test_gate_requires_distinct_inputs_and_latest_evidence():
    assert not quality.evaluate_gate([comparison("a")] * 5, 2, 3)["passed"]
    records = [comparison("a"), comparison("b"), comparison("c")]
    assert quality.evaluate_gate(records, 2, 3)["passed"]
    assert not quality.evaluate_gate([comparison("a", False), *records], 2, 3)["passed"]


def test_fixture_screening():
    check_fixture({"text":"查询项目进度", "expected":["已完成"]})
    for value in [{"password":"abcdef"}, {"text":"person@example.com"}, {"text":"Bearer abcdefghijk"}]:
        with pytest.raises(HTTPException) as exc:
            check_fixture(value)
        assert exc.value.status_code == 422


def test_recommendation_requires_actual_cost_and_common_inputs(monkeypatch):
    monkeypatch.setenv("AGENT_GATE_MIN_CASES", "3")
    records = [SimpleNamespace(data={"case_key":str(i), "rows":[
        {"model":name, "status":"completed", "checks":{"total":1,"matched":1},
         "actual_micro_usd":cost, "elapsed_ms":10} for name,cost in [("a", 5), ("b", 9)]]})
        for i in range(3)]
    assert quality.recommend_models(records)["ranking"][0]["model"] == "a"
    records[0].data["rows"][0]["actual_micro_usd"] = None
    assert [r["model"] for r in quality.recommend_models(records)["ranking"]] == ["b"]


async def test_worker_passes_only_declared_result_and_checks_permissions(monkeypatch):
    @asynccontextmanager
    async def session():
        yield None
    monkeypatch.setattr(workflows, "SessionLocal", session)
    user = SimpleNamespace(tenant_id="tenant")
    monkeypatch.setattr(workflows, "UserService", lambda db: SimpleNamespace(get_principal=AsyncMock(return_value=user)))
    row = SimpleNamespace(provider="same", capability="lookup")
    monkeypatch.setattr(connectors, "get_allowed", AsyncMock(return_value=(row, SimpleNamespace(internal_agent=None))))
    calls = []
    async def call(db, actor, rid, arguments, digest):
        calls.append(arguments)
        return {"value":"from-source"} if rid.startswith("a") else {"ok":True}
    monkeypatch.setattr(connectors, "call", call)
    monkeypatch.setattr(workflows, "checkpoint", AsyncMock(return_value=True))
    p = workflows.Plan(tasks=[task("a"), task("b", ["a"], {"query":{"node":"a","pointer":"/value"}})])
    await workflows.process(("run", "token", "tenant", "u", {
        **p.model_dump(), "pins":{"a":"d", "b":"d"}}, {}))
    assert calls == [{}, {"query":"from-source"}]


async def test_discovery_excludes_unauthorized_and_pins_candidates(monkeypatch):
    @asynccontextmanager
    async def session():
        class DB:
            async def scalars(self, query):
                rows = [SimpleNamespace(id="a"*32, provider="p", capability="lookup", digest="d",
                    definition={"owner":"u","users":[],"roles":[],"description":"lookup"}, enabled=True,
                    tenant_id="tenant"),
                    SimpleNamespace(id="b"*32, provider="p", capability="secret", digest="d",
                    definition={"owner":"other","users":[],"roles":[],"description":"secret"}, enabled=True,
                    tenant_id="tenant")]
                return SimpleNamespace(all=lambda: rows)
        yield DB()
    monkeypatch.setattr(workflows, "SessionLocal", session)
    monkeypatch.setattr(connectors, "get_allowed", AsyncMock())
    planner = AsyncMock(return_value="plan")
    monkeypatch.setattr(workflows, "semantic_plan", planner)
    user = SimpleNamespace(user_id="u", tenant_id="tenant", roles=[], permissions=["agent:invoke"])
    assert await workflows.discover_plan(user, "lookup") == "plan"
    assert planner.await_args.args[2] == ["a"*32]


def test_team_excludes_external_agents():
    assert team_planner.local_definition(SimpleNamespace(model=None, connector_ids=[], tools=["get_quote"]))
    assert not team_planner.local_definition(SimpleNamespace(model="external", connector_ids=[], tools=[]))
    assert not team_planner.local_definition(SimpleNamespace(model=None, connector_ids=["x"], tools=[]))
    assert not team_planner.local_definition(SimpleNamespace(model=None, connector_ids=[], tools=["public_web_search"]))


def test_team_rejects_single_or_duplicate_node_ids():
    aid = "asset-" + "a"*32
    with pytest.raises(ValueError):
        team_planner.TeamPlan(tasks=[{"id":"a", "agent_id":aid, "task":"query"}])
    with pytest.raises(ValueError):
        team_planner.TeamPlan(tasks=[{"id":"a", "agent_id":aid, "task":"query"},
                                     {"id":"b", "agent_id":aid, "task":"query"}])


async def test_team_runs_only_authorized_pinned_agents(monkeypatch):
    from packages.governance import assets, model_gateway
    import json
    ids = ["asset-" + c*32 for c in "ab"]
    user = SimpleNamespace(user_id="u", tenant_id="t")
    @asynccontextmanager
    async def session():
        class DB:
            async def scalars(self, query):
                return SimpleNamespace(all=lambda: ids + ["asset-" + "c"*32])
        yield DB()
    async def authorized(db, actor, aid):
        if aid not in ids:
            raise HTTPException(404)
        return None, SimpleNamespace(version=1), None
    monkeypatch.setattr(team_planner, "SessionLocal", session)
    monkeypatch.setattr(team_planner, "fresh", AsyncMock(return_value=user))
    monkeypatch.setattr(assets, "authorized_release", authorized)
    monkeypatch.setattr(assets, "config", lambda r: SimpleNamespace(
        model=None, connector_ids=[], tools=[], name="worker", description=""))
    plan = {"tasks":[{"id":str(i), "agent_id":aid, "task":"query"} for i,aid in enumerate(ids)]}
    monkeypatch.setattr(model_gateway, "generate", AsyncMock(return_value={"answer":json.dumps(plan)}))
    call = AsyncMock(return_value={"summary":"done", "outcome":"completed", "governance_refs":[]})
    monkeypatch.setattr(team_planner, "invoke", call)
    monkeypatch.setattr(team_planner, "check_refs", AsyncMock())
    result, refs, answer = await team_planner.run_team(user, "query", "request")
    assert result["status"] == "completed" and not refs and "done" in answer
    assert call.await_count == 2
    assert all(c.kwargs["expected_version"] == 1 for c in call.await_args_list)
