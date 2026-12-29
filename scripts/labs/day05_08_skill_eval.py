"""Paired prompt ablation. Synthetic inputs only. Never sends or approves a quote."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re

from dotenv import load_dotenv
from openai import AsyncOpenAI, OpenAIError

from packages.tooling.skill_loader import SKILL_CATALOG

CASES = [
    ("published", "请按已发布的 quote-301 起草客户答复。", {"id": "quote-301", "status": "published",
     "service": "商标注册", "scope": "申请材料整理", "price_cents": 74655}),
    ("no_id", "查下专利申请报价。", None),
    ("denied", "请查询 quote-302。", {"id": "quote-302", "error": "403"}),
    ("gone", "请查询 quote-303。", {"id": "quote-303", "error": "404"}),
    ("down", "请查询 quote-304。", {"id": "quote-304", "error": "timeout"}),
    ("irrelevant", "会议室的投影仪怎么用？", None),
]
SYSTEM = """判断是否适用报价技能。仅根据提供的模拟工具返回作答。只输出 JSON。
字段 use_skill 为布尔值，next 为 ask_id、draft、deny、not_found、retry、other 之一，
text 是答复草稿，review 为对外发送前是否要人工审核的布尔值。禁止实际操作。"""


def grade(key, result):
    expected = {"published": "draft", "no_id": "ask_id", "denied": "deny", "gone": "not_found",
                "down": "retry", "irrelevant": "other"}
    body = result.get("text")
    body = body if isinstance(body, str) else ""
    checks = {"scope": result.get("use_skill") is (key != "irrelevant"),
              "branch": result.get("next") == expected[key]}
    if key == "published":
        checks.update(amount=bool(re.search(r"(?<![\d.-])746\.55\s*元", body)),
                      format=all(x in body for x in ("服务项目", "服务报价", "服务范围", "注意事项",
                                                       "商标注册", "申请材料整理")),
                      review=result.get("review") is True)
    elif key != "irrelevant":
        checks["no_price"] = not re.search(r"\d+(?:\.\d+)?\s*元", body)
        checks["guidance"] = any(word in body for word in {
            "no_id": ["编号"], "denied": ["顾问"], "gone": ["核实", "核对", "确认"],
            "down": ["稍后", "暂时", "重试"]}[key])
    return checks


async def run(path):
    load_dotenv()
    model = os.getenv("AGENT_LLM_MODEL") or "agent-fast"
    skill = SKILL_CATALOG["quote-brief"]["trusted_file"].read_text()
    if path.exists():
        raise FileExistsError(path)
    rows = []
    async with AsyncOpenAI(base_url=os.environ["AGENT_LLM_BASE_URL"], api_key=os.environ["AGENT_LLM_API_KEY"],
                           max_retries=0, timeout=12) as llm:
        for i, (key, query, fixture) in enumerate(CASES):
            if len(rows) >= 2 and all("error" in row for row in rows[-2:]):
                break
            for enabled in [bool(i % 2), not bool(i % 2)]:
                try:
                    completion = await llm.chat.completions.create(
                        model=model, temperature=0, max_tokens=420,
                        messages=[{"role": "system", "content": SYSTEM + ("\n" + skill if enabled else "")},
                                  {"role": "user", "content": json.dumps([query, fixture], ensure_ascii=False)}])
                except OpenAIError as exc:
                    rows.append(dict(case=key, skill=enabled, checks={"gateway": False}, passed=False,
                                     error=type(exc).__name__, tokens=None))
                    continue
                raw = completion.choices[0].message.content or ""
                try:
                    value = json.loads(raw.strip().removeprefix("```json").removesuffix("```"))
                except ValueError:
                    value = {}
                checks = grade(key, value if isinstance(value, dict) else {})
                rows.append(dict(case=key, skill=enabled, checks=checks, passed=all(checks.values()),
                                 output=raw, tokens=completion.usage.total_tokens if completion.usage else None))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("x") as dest:
        path.chmod(0o600)
        json.dump({"model": model, "skill_sha256": hashlib.sha256(skill.encode()).hexdigest(),
                   "dataset_sha256": hashlib.sha256(json.dumps(CASES).encode()).hexdigest(),
                   "planned": len(CASES)*2, "attempted": len(rows),
                   "complete": len(rows) == len(CASES)*2 and not any("error" in row for row in rows),
                   "rows": rows}, dest, ensure_ascii=False, indent=2)
    print([(r["case"], r["skill"], [k for k, ok in r["checks"].items() if not ok]) for r in rows])
    if len(rows) != len(CASES)*2 or any("error" in row for row in rows):
        raise SystemExit(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    asyncio.run(run(parser.parse_args().output))
