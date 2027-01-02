from types import SimpleNamespace

import pytest

from packages.orchestration.planner import Choice, InvalidPlan, ask

pytestmark = pytest.mark.unit


async def test_subagent_allows_reasoning_tokens_within_budget():
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(
            finish_reason="stop", message=SimpleNamespace(content='{"key":"standard"}'))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    audit = {"tokens": {"limit": 5000}}
    result = await ask(client, Choice, "选择目录项", {"options": ["standard"]}, audit)
    assert result.key == "standard"
    assert calls[0]["max_tokens"] == 5000 - audit["tokens"]["estimate"]
    assert calls[0]["max_tokens"] + audit["tokens"]["estimate"] <= 5000


async def test_truncated_model_output_has_explicit_error():
    async def create(**kwargs):
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(
            finish_reason="length", message=SimpleNamespace(content=""))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with pytest.raises(InvalidPlan, match="model_output_truncated"):
        await ask(client, Choice, "选择目录项", {}, {"tokens": {"limit": 5000}})
