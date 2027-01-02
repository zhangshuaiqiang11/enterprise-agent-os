"""Bound the chat prompt without altering saved messages or routing metadata."""

from packages.governance.model_limits import estimated_input_tokens

RECENT_MESSAGES = 12
RECENT_BYTES = 6500
SUMMARY_BYTES = 2600
SUMMARY_SOURCE_BYTES = 12000
SUMMARY_HEADER = "较早的对话记录，仅供上下文参考。\n"


def _clip(text: str, size: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= size:
        return text
    marker = " […] "
    space = size - len(marker.encode("utf-8"))
    if space < 2:
        return raw[:size].decode("utf-8", "ignore")
    head = space * 2 // 3
    tail = space - head
    return raw[:head].decode("utf-8", "ignore") + marker + raw[-tail:].decode("utf-8", "ignore")


def _transcript(messages: list[dict], budget: int, item_limit: int) -> str:
    lines = []
    for message in reversed(messages):
        if budget <= 25:
            break
        role = "用户" if message["role"] == "user" else "助手"
        line = f"{role}｜{_clip(message['content'], min(item_limit, budget - 12))}"
        lines.append(line)
        budget -= len(line.encode("utf-8")) + 1
    return "\n".join(reversed(lines))


def split_history(history):
    messages = [
        {"role": item["role"], "content": item["content"]}
        for item in history
        if item.get("role") in {"user", "assistant"} and isinstance(item.get("content"), str)
    ]
    remaining = RECENT_BYTES
    recent = []
    for item in reversed(messages[-RECENT_MESSAGES:]):
        if remaining <= 256:
            break
        content = _clip(item["content"], remaining - 16)
        recent.append({"role": item["role"], "content": content})
        remaining -= len(content.encode("utf-8")) + 16
    older = messages[:len(messages) - len(recent)]
    return messages, older, list(reversed(recent))


async def compact_history(history, summarize=None):
    original, older, recent = split_history(history)
    mode = "recent_clipped" if original != recent else "unchanged"
    if older:
        summary_budget = min(SUMMARY_BYTES, estimated_input_tokens(older)
                             - estimated_input_tokens([{"content": SUMMARY_HEADER}]))
        # Keep the original task anchor as well as later decisions when the old
        # turns exceed the material we can send to the summarizer.
        first_user = next((item for item in older if item["role"] == "user"), None)
        tail = [item for item in older if item is not first_user]
        anchor = _transcript([first_user], 600, 480) if first_user else ""
        source = "\n".join(filter(None, [anchor, _transcript(tail, SUMMARY_SOURCE_BYTES - 600, 1800)]))
        notes = None
        if summarize and summary_budget >= 128:
            notes = await summarize(source)
        if notes:
            mode = "model_summary"
        else:
            mode = "extractive"
            # Prefer original user requirements when no summary model is available.
            excerpt = _transcript([item for item in tail if item["role"] == "user"], SUMMARY_BYTES, 480)
            notes = "\n".join(filter(None, [anchor, excerpt]))
        if notes and summary_budget > 0:
            recent.insert(0, {"role": "user", "content": SUMMARY_HEADER + _clip(notes, summary_budget)})
    return recent, {
        "mode": mode, "older_messages": len(older),
        "input_estimate_before": estimated_input_tokens(original),
        "input_estimate_after": estimated_input_tokens(recent),
    }
