from packages.governance.model_usage import model_usage_scope, record_model_usage


def test_model_usage_records_exact_cost_and_latency_without_content(monkeypatch):
    monkeypatch.setenv(
        "AGENT_MODEL_POLICIES",
        '{"agent-fast":{"model":"qwen3","modalities":["text"],"tenants":["t"],'
        '"input_micro_usd_per_million":2000000,"output_micro_usd_per_million":4000000,'
        '"daily_micro_usd":1000000}}',
    )
    with model_usage_scope() as calls:
        record_model_usage(
            stage="chat_answer",
            model="qwen3",
            price_alias="agent-fast",
            usage={"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
            elapsed_ms=120.5,
            ttft_ms=40.0,
            tpot_ms=8.0,
        )

    assert len(calls) == 1
    assert calls[0]["input_tokens"] == 10
    assert calls[0]["output_tokens"] == 3
    assert calls[0]["total_tokens"] == 13
    assert calls[0]["cost_micro_usd"] == 32
    assert calls[0]["cost_basis"] == "configured_token_price"
    assert calls[0]["elapsed_ms"] == 120.5
    assert calls[0]["ttft_ms"] == 40.0
    assert calls[0]["tpot_ms"] == 8.0
    assert not {"prompt", "answer", "text", "messages"} & calls[0].keys()


def test_cost_stays_unknown_without_usage_or_a_configured_price(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_POLICIES", "{}")
    with model_usage_scope() as calls:
        record_model_usage(stage="chat_intent", model="unpriced", usage=None, elapsed_ms=11.0)
        record_model_usage(
            stage="chat_answer",
            model="unpriced",
            usage={"prompt_tokens": 2, "completion_tokens": 1},
            elapsed_ms=20.0,
        )

    assert len(calls) == 2
    assert calls[0]["input_tokens"] is None and calls[0]["output_tokens"] is None
    assert calls[0]["cost_micro_usd"] is None
    assert calls[1]["input_tokens"] == 2 and calls[1]["output_tokens"] == 1
    assert calls[1]["cost_micro_usd"] is None
    assert all(call["cost_basis"] == "unknown" for call in calls)


def test_usage_outside_a_request_scope_does_not_leak_to_next_request(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_POLICIES", "{}")
    with model_usage_scope() as first:
        record_model_usage(stage="chat_intent", model="model-a", usage={}, elapsed_ms=1)
    with model_usage_scope() as second:
        assert second == []
    assert len(first) == 1
