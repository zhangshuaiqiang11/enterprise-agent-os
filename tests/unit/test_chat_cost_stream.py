import json
from types import SimpleNamespace

import pytest

from packages.governance.model_usage import record_model_usage


@pytest.mark.asyncio
async def test_onboarding_stream_persists_route_model_usage(monkeypatch):
    from apps.admin_api.routers import studio

    saved = {}
    monkeypatch.setattr(studio, "chat_context", lambda _body, _user: _async_value(([], None)))

    async def detect(_text, _history, _user, _memory=None):
        record_model_usage(stage="chat_intent", model="agent-fast", price_alias="agent-fast",
                           usage={"prompt_tokens": 8, "completion_tokens": 2}, elapsed_ms=31)
        return {"intent": "onboarding", "label": "入职规划", "confidence": "high",
                "suggested_route": "plan", "slots": {"position": "客服"}}

    async def save(body, request, user, parsed, reply, meta, title=None, usage_calls=None):
        saved.update(reply=reply, meta=meta, usage_calls=list(usage_calls or []), title=title)
        return "a" * 32

    monkeypatch.setattr(studio, "detect_chat_intent", detect)
    monkeypatch.setattr(studio, "attach_review_confirmation", _async_noop)
    monkeypatch.setattr(studio, "save_chat", save)
    body = studio.IntentBody(text="客服新人入职，帮我规划账号和知识库")
    request = SimpleNamespace(state=SimpleNamespace(request_id="request-cost-test"))
    user = SimpleNamespace(user_id="user", username="user", tenant_id="tenant",
                           roles=(), permissions=("agent:invoke",))

    response = await studio.general_chat_stream(body, request, user)
    chunks = [chunk async for chunk in response.body_iterator]
    payloads = [json.loads(chunk.removeprefix("data: ")) for chunk in chunks if chunk.startswith("data: ")]

    assert saved["reply"] == ""
    assert saved["usage_calls"][0]["stage"] == "chat_intent"
    assert saved["usage_calls"][0]["input_tokens"] == 8
    assert saved["meta"]["metrics"]["e2e_first_token_ms"] is None
    assert isinstance(saved["meta"]["metrics"]["response_total_ms"], (int, float))
    assert any(item.get("type") == "route" and item.get("id") == "a" * 32 for item in payloads)


async def _async_value(value):
    return value


async def _async_noop(*_args):
    return None

