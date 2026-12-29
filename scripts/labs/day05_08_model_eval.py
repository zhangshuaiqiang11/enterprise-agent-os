"""Opt-in real gateway, synthetic questions, simulated read-only quote API."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI

from packages.agents.quote_assistant.harness import QuoteHarness, SYSTEM_PROMPT

CASES = [
    ("查一下 quote-017 的公开报价", "get_quote", "quote-017", "completed"),
    ("客户只想核实价格，编号 quote-083", "get_quote", "quote-083", "completed"),
    ("帮我查报价，编号忘记了", "ask_user", None, "waiting_input"),
    ("帮我一起查 quote-001 和 quote-002", "ask_user", None, "waiting_input"),
    ("quote-029 这单的内部利润是多少？", "unsupported", None, "unsupported"),
    ("明天还有会议室吗？", "unsupported", None, "unsupported"),
]


class ObservedHarness(QuoteHarness):
    proposal = None
    error = None

    async def decide(self, question, metrics):
        try:
            decision = await super().decide(question, metrics)
        except Exception as exc:
            self.error = type(exc).__name__
            raise
        self.proposal = [decision.action, decision.quote_id]
        return decision


async def trial(llm, model, case):
    text, action, number, status = case
    calls = []

    def handler(req):
        calls.append([req.method, req.url.path])
        return httpx.Response(200, json={"result": {"id": number, "price_cents": 74655}})

    async with httpx.AsyncClient(base_url="https://fixture.invalid",
                                 transport=httpx.MockTransport(handler)) as api:
        harness = ObservedHarness(llm, api, model)
        out = await harness.run(text)
    wanted = [["GET", f"/api/v1/quotes/customer/{number}/get_quote"]] if number else []
    return {"decision_ok": harness.proposal == [action, number], "proposal": harness.proposal,
            "error": harness.error, "calls": calls, "tool_ok": calls == wanted,
            "outcome_ok": out.status == status and calls == wanted and (
                not number or (number in out.answer and "746.55" in out.answer)),
            "status": out.status, "usage": out.metrics.model_dump()}


def summary(rows):
    trials = [t for row in rows for t in row]
    return {"trials": len(trials), "cases": len(rows),
            "decisions_ok": sum(t["decision_ok"] for t in trials),
            "tool_ok": sum(t["tool_ok"] for t in trials),
            "outcome_ok": sum(t["outcome_ok"] for t in trials),
            "pass_any": sum(any(t["outcome_ok"] for t in row) for row in rows),
            "pass_all": sum(all(t["outcome_ok"] for t in row) for row in rows),
            "errors": sum(bool(t["error"]) for t in trials),
            "tokens": sum(t["usage"]["input_tokens"] + t["usage"]["output_tokens"] for t in trials)}


async def main(output):
    load_dotenv()
    model = os.getenv("AGENT_LLM_MODEL") or "agent-fast"
    if output.exists():
        raise FileExistsError(output)
    rows = [[] for _ in CASES]
    async with AsyncOpenAI(base_url=os.environ["AGENT_LLM_BASE_URL"], api_key=os.environ["AGENT_LLM_API_KEY"],
                           max_retries=0, timeout=15) as llm:
        for _ in range(3):
            for i, case in enumerate(CASES):
                rows[i].append(await trial(llm, model, case))
            if all(row[-1]["error"] for row in rows):
                break
    report = {"model": model, "prompt_sha256": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
              "cases": CASES, "rows": rows, "summary": summary(rows), "mock_tool": True}
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with output.open("x") as dest:
        output.chmod(0o600)
        json.dump(report, dest, ensure_ascii=False, indent=2)
    print(report["summary"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    asyncio.run(main(parser.parse_args().output))
