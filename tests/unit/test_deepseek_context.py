import pytest

from packages.governance.model_limits import (
    DEEPSEEK_MAX_OUTPUT_TOKENS, deepseek_options, estimated_input_tokens, request_output_limit,
)
from packages.orchestration.context_compaction import compact_history


def test_deepseek_model_ceiling_and_gateway_limit(monkeypatch):
    monkeypatch.setenv("AGENT_DEEPSEEK_REQUEST_TOKENS", "20000")
    monkeypatch.setenv("AGENT_DEEPSEEK_REASONING", "max")
    messages = [{"role": "user", "content": "简短回复"}]
    options = deepseek_options("agent-fast", messages)
    assert DEEPSEEK_MAX_OUTPUT_TOKENS == 393216
    assert options["max_tokens"] + estimated_input_tokens(messages) == 20000
    assert options["reasoning_effort"] == "max"
    assert deepseek_options("agent-fast", messages, structured=True)["reasoning_effort"] == "none"
    monkeypatch.setenv("AGENT_DEEPSEEK_REQUEST_TOKENS", "1048576")
    assert request_output_limit(9_999_999, 1000) == DEEPSEEK_MAX_OUTPUT_TOKENS
    assert deepseek_options("qwen-vl-ocr", messages, requested=1800) == {"max_tokens": 1800}


@pytest.mark.asyncio
async def test_context_summary_preserves_recent_turns_and_shrinks_input():
    history = [
        {"role": "user", "content": "项目名雨燕，交付 HTML。" + "背景材料。" * 90},
        {"role": "assistant", "content": "[受控业务结果仅在授权页面查看，不进入模型上下文]", "chat_task": {"id": "internal"}},
    ]
    history += [{"role": "user", "content": f"跟进第{i}项"} for i in range(13)]

    async def summarize(transcript):
        assert "雨燕" in transcript
        assert "chat_task" not in transcript
        return "用户要求用 HTML 交付项目雨燕。"

    messages, metrics = await compact_history(history, summarize=summarize)
    assert metrics["mode"] == "model_summary"
    assert metrics["input_estimate_after"] < metrics["input_estimate_before"]
    assert "雨燕" in messages[0]["content"]
    assert messages[-1] == history[-1]
    assert history[1]["chat_task"] == {"id": "internal"}


@pytest.mark.asyncio
async def test_context_model_failure_keeps_extractive_user_requirements():
    history = [{"role": "user", "content": "开头要求保留第三版。" + "补充。" * 90}]
    history += [{"role": "assistant", "content": "收到"} for _ in range(12)]

    async def unavailable(_transcript):
        return None

    messages, metrics = await compact_history(history, summarize=unavailable)
    assert metrics["mode"] == "extractive"
    assert "保留第三版" in messages[0]["content"]
    assert messages[-12:] == history[-12:]
    assert metrics["summary"]
    assert metrics["covered_messages"] == 1
