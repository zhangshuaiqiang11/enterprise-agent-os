"""DeepSeek model capabilities and local per-request admission limits."""

import os

DEEPSEEK_CONTEXT_TOKENS = 1_048_576
DEEPSEEK_MAX_OUTPUT_TOKENS = 393_216
DEEPSEEK_ALIASES = frozenset({"agent-fast", "agent-medium"})


def is_deepseek(model: str) -> bool:
    name = model.rsplit("/", 1)[-1].lower()
    return name in DEEPSEEK_ALIASES or name.startswith("deepseek-")


def estimated_input_tokens(messages) -> int:
    # UTF-8 bytes bound text token counts conservatively. Keep chat framing
    # overhead and multimodal reservations separate from visible characters.
    return 256 + sum(
        len(message["content"].encode("utf-8")) + 16
        for message in messages if isinstance(message["content"], str)
    )


def request_output_limit(requested: int, input_tokens: int) -> int:
    try:
        window = int(os.getenv("AGENT_DEEPSEEK_REQUEST_TOKENS", "20000"))
    except ValueError:
        window = 20000
    from packages.tooling.quota_policy import cached_request_tokens
    window = cached_request_tokens(window)
    window = max(64, min(window, DEEPSEEK_CONTEXT_TOKENS))
    return max(0, min(requested, DEEPSEEK_MAX_OUTPUT_TOKENS, window - input_tokens))


def reasoning_options(*, structured: bool = False) -> dict:
    key = "AGENT_DEEPSEEK_STRUCTURED_REASONING" if structured else "AGENT_DEEPSEEK_REASONING"
    default = "none" if structured else "high"
    effort = os.getenv(key, default).strip().lower()
    if effort not in {"none", "low", "high", "max"}:
        effort = default
    return {"reasoning_effort": effort}


def deepseek_options(model: str, messages, *, requested=None, structured=False) -> dict:
    if not is_deepseek(model):
        return {"max_tokens": 2048 if requested in (None, DEEPSEEK_MAX_OUTPUT_TOKENS) else requested}
    requested = DEEPSEEK_MAX_OUTPUT_TOKENS if requested is None else requested
    limit = request_output_limit(requested, estimated_input_tokens(messages))
    if limit < 1:
        raise ValueError("DeepSeek request token allowance exhausted by input")
    return {"max_tokens": limit, **reasoning_options(structured=structured)}
