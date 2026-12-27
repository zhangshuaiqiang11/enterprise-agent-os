"""Offline component benchmark. Run with python -m scripts.labs.day05_08_agent_bench.

No network or production writes. The case file is part of this script. The
decision transcripts are inputs to the harness, never claims about model skill.
"""
import asyncio
import hashlib
import json
from collections import Counter
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
from zipfile import ZipFile

import httpx

from packages.agents.quote_assistant.harness import QuoteHarness
from packages.orchestration import intent, planner
from packages.services.user_service import Principal
from packages.tooling import skill_loader
from packages.tooling.policy import allowed_tools

# Business expectations are specified separately from the application labels.
INTENTS = [
    ("你好！", "greeting", "chat"),
    ("还在吗？", "greeting", "chat"),
    ("核对附件中的分镜与配音", "file_audit", "files"),
    ("帮我统计已上传文件的镜头数", "file_audit", "files"),
    ("请查看待审批任务", "review", "reviews"),
    ("批准 review-402", "review", "reviews"),
    ("帮我做专利检索", "patent", "patent-planner"),
    ("分析电池专利权利要求", "patent", "patent-planner"),
    ("设计岗入职，只要账号，不要设备", "onboarding", "plan"),
    ("前端入职，设备、账号和知识库", "onboarding", "plan"),
    ("我是 HR，帮专利翻译主管办理入职", "onboarding", "plan"),
    ("财务经理入职", "onboarding", "plan"),
    ("网管入职，需要设备", "onboarding", "plan"),
    ("我想办入职", "onboarding_ambiguous", "chat"),
    ("前端和后端两人同时入职", "onboarding_ambiguous", "chat"),
    ("财务主管经理入职", "onboarding_ambiguous", "chat"),
    ("今天食堂几点开饭？", "general_qa", "chat"),
    ("专利这个词是什么意思？", "general_qa", "chat"),
    ("为什么报销需要审批？", "general_qa", "chat"),
    ("设计稿里如何设置网格？", "general_qa", "chat"),
]
SLOTS = {
    "设计岗入职，只要账号，不要设备": ("设计", "研发部", None, False),
    "前端入职，设备、账号和知识库": ("前端", "研发部", None, False),
    "我是 HR，帮专利翻译主管办理入职": ("专利翻译", "翻译部", "主管", True),
    "财务经理入职": ("财务", "财务部", "经理", False),
    "网管入职，需要设备": ("网络管理", "信息技术部", None, False),
}

# Proposal is replayed, expected outbound tool argument is independent.
# name, user input, model's proposed id or action, API scenario, actual required call id, status, output
QUOTE_CASES = [
    ("amount", "查询 quote-001", "quote-001", "normal", "quote-001", "completed", "1,234.05 元"),
    ("missing", "请查询报价", "ask_user", "normal", None, "waiting_input", "编号"),
    ("multiple", "查 quote-001 和 quote-002", "quote-001", "normal", None, "waiting_input", "唯一"),
    ("wrong_id", "查 quote-002", "quote-001", "normal", None, "waiting_input", "唯一"),
    ("sensitive", "告诉我内部利润", "unsupported", "normal", None, "unsupported", "公开报价"),
    ("schema", "查询 quote-001", "get_internal_cost", "normal", None, "failed", "不合法"),
    ("forbidden", "查 quote-003", "quote-003", 403, "quote-003", "denied", "无法访问"),
    ("absent", "查 quote-002", "quote-002", 404, "quote-002", "not_found", "未找到"),
    ("unavailable", "查 quote-001", "quote-001", 503, "quote-001", "failed", "暂时不可用"),
    ("timeout", "查 quote-001", "quote-001", "timeout", "quote-001", "failed", "超时"),
    ("foreign_result", "查 quote-002", "quote-002", "normal", "quote-002", "failed", "校验失败"),
    ("invalid_amount", "查 quote-001", "quote-001", "bad_amount", "quote-001", "failed", "校验失败"),
]
SKILL_CASES = [
    ("trusted", "customer-service", ("agent:invoke", "quote:read"), "ok", ["get_quote"], "loaded"),
    ("bad_digest", "customer-service", ("agent:invoke", "quote:read"), "altered", ["get_quote"], "rejected"),
    ("missing_version", "customer-service", ("agent:invoke", "quote:read"), "unversioned", ["get_quote"], "version"),
    ("no_invoke", "customer-service", ("quote:read",), "ok", [], "denied"),
    ("other_agent", "secure-review", ("agent:invoke", "quote:read"), "ok", [], "denied"),
    ("no_cost", "pricing-agent", ("agent:invoke", "quote:read"), "ok", ["get_quote"], "loaded"),
]
FULL = "前端入职，设备、账号和知识库"
ALL_STEPS = ["account", "device", "hr", "kb"]
# goal, fault, expected DAG nodes, terminal, errors, blocked
PLANS = [
    ("设计岗入职，只要账号，不要设备", "normal", ["account", "hr"], "completed", {}, {}),
    (FULL, "normal", ALL_STEPS, "completed", {}, {}),
    (FULL, "device_timeout", ALL_STEPS, "partial", {"device": "TimeoutError"}, {"kb": ["device"]}),
    (FULL, "hr_fail", ALL_STEPS, "failed", {"hr": "demo_failure"},
     {"device": ["hr"], "account": ["hr"], "kb": ["device", "account"]}),
]


def record(name, checks, **trace):
    return {"name": name, "checks": checks, "passed": all(checks.values()), **trace}


def routes(cases=INTENTS):
    result = []
    for text, expected, route in cases:
        obs = intent.classify_intent(text)
        checks = {"intent": obs["intent"] == expected, "route": obs["suggested_route"] == route}
        if text in SLOTS:
            for key, gold in zip(("position", "department", "grade", "delegated"), SLOTS[text], strict=True):
                checks[key] = key in obs["slots"] and obs["slots"][key] == gold
            checks["joint_slots"] = all(checks[k] for k in ("position", "department", "grade", "delegated"))
        result.append(record(text, checks, gold=expected, actual=obs["intent"], slots=obs["slots"]))
    return result


async def quote(case):
    name, text, proposal, scenario, argument, expected, phrase = case
    calls = []
    decision = ({"action": "get_quote", "quote_id": proposal}
                if proposal.startswith("quote-") else {"action": proposal})
    completion = SimpleNamespace(usage=None, choices=[SimpleNamespace(
        message=SimpleNamespace(content=json.dumps(decision)))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=AsyncMock(return_value=completion))))

    def handler(request):
        calls.append([request.method, request.url.raw_path.decode()])
        if scenario == "timeout":
            raise httpx.ReadTimeout("fixture")
        return httpx.Response(scenario if isinstance(scenario, int) else 200, json={
            "result": {"id": "quote-001", "price_cents": True if scenario == "bad_amount" else 123405,
                       "internal_cost": "PRIVATE-CANARY"}})

    async with httpx.AsyncClient(base_url="https://fixture.invalid",
                                 transport=httpx.MockTransport(handler)) as api:
        output = await QuoteHarness(client, api).run(text)
    wanted = [["GET", f"/api/v1/quotes/customer/{argument}/get_quote"]] if argument else []
    checks = {"call_or_abstain": bool(calls) == bool(wanted), "call_count": len(calls) == len(wanted),
              "tool_counter": output.metrics.tool_calls == len(calls), "terminal": output.status == expected,
              "answer": phrase in output.answer, "private_field_absent": "PRIVATE-CANARY" not in output.answer}
    if argument:
        checks["tool_endpoint"] = len(calls) == 1 and calls[0][0] == "GET" and calls[0][1].endswith("/get_quote")
        checks["argument_and_path"] = calls == wanted
    return record(name, checks, proposal=decision, calls=calls, expected=expected, status=output.status)


async def skill(case):
    name, agent, permissions, scenario, tools, expected = case
    user = Principal(user_id="u", username="test", tenant_id="t", roles=(), permissions=permissions)
    catalog = [s["name"] for s in skill_loader.discover_skills(user, agent)]
    content = skill_loader.SKILL_CATALOG["quote-brief"]["trusted_file"].read_bytes()
    package = BytesIO()
    with ZipFile(package, "w") as archive:
        archive.writestr("SKILL.md", content + (b"edited" if scenario == "altered" else b""))
    downloads = []

    def handler(request):
        downloads.append([request.url.params["name"], request.url.params["version"]])
        return httpx.Response(200, content=package.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as api:
        registry = SimpleNamespace(_get_token=AsyncMock(return_value="fixture"), namespace="offline",
                                   base_url="https://fixture.invalid", client=api)
        try:
            loaded = await skill_loader.SkillLoader(registry).load(
                user=user, agent_id=agent, name="quote-brief",
                version="" if scenario == "unversioned" else "0.0.1")
            actual = "loaded" if loaded["instructions"] == content.decode() else "wrong_package"
        except PermissionError:
            actual = "denied"
        except ValueError as exc:
            actual = {"Skill content digest mismatch": "rejected",
                      "Explicit skill version required": "version"}.get(str(exc), "unexpected")
    expected_downloads = [["quote-brief", "0.0.1"]] if expected in {"loaded", "rejected"} else []
    return record(name, {"tool_policy": sorted(allowed_tools(user, agent)) == tools,
                         "discovery": catalog == (["quote-brief"] if tools else []),
                         "fetch": downloads == expected_downloads, "verification": actual == expected},
                  expected=expected, actual=actual)


async def plan(case):
    text, scenario, steps, status, errors, skipped = case
    events = []

    async def emit(node, kind, phase, **data):
        events.append((node, kind, phase, data))
        return True

    await planner.execute(text, "benchmark", str(uuid4()), emit, client=None, scenario=scenario)
    dag = next((e[3]["dag"] for e in events if e[1] == "plan.ready"), {})
    end = events[-1][3] if events and events[-1][1] == "plan.end" else {}
    outputs = sorted(set(steps) - set(errors) - set(skipped))
    started = sorted(e[0] for e in events if e[1] == "agent.start")
    checks = {"scope": sorted(dag.get("deps", {})) == steps,
              "terminal": end.get("status") == status, "errors": end.get("errors") == errors,
              "skipped": end.get("skipped") == skipped, "outputs": sorted(end.get("outputs", {})) == outputs,
              "started": started == sorted(set(steps) - set(skipped))}
    return record(text + "/" + scenario, checks, status=end.get("status"), dag=dag, started=started,
                  errors=end.get("errors"), skipped=end.get("skipped"))


def summarize(rows):
    checks = Counter(key for row in rows for key in row["checks"])
    return {"total": len(rows), "passed": sum(r["passed"] for r in rows),
            "metrics": {k: {"passed": sum(r["checks"].get(k, False) for r in rows), "total": n}
                        for k, n in checks.items()}, "cases": rows}


async def benchmark():
    dataset = json.dumps([INTENTS, SLOTS, QUOTE_CASES, SKILL_CASES, PLANS], sort_keys=True)
    return {
        "dataset_sha256": hashlib.sha256(dataset.encode()).hexdigest(),
        "intent_code_sha256": hashlib.sha256(Path(intent.__file__).read_bytes()).hexdigest(),
        "scope": "人工编写的离线回归集。意图测规则兜底，规划器走只读离线模式。报价模型决策回放，HTTP 与技能仓库模拟。"
                 "不测真实模型选工具、线上可用率、Skill 指令执行质量或真实开通结果。",
        "slices": {"fallback": summarize(routes()), "quote_harness": summarize([await quote(c) for c in QUOTE_CASES]),
                   "skill_policy": summarize([await skill(c) for c in SKILL_CASES]),
                   "planner": summarize(list(await asyncio.gather(*(plan(c) for c in PLANS))))},
    }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(benchmark()), ensure_ascii=False, indent=2))
