"""压缩发给模型的聊天提示，不改写已保存的原文和路由状态。"""

from packages.governance.model_limits import estimated_input_tokens

RECENT_MESSAGES = 12
# 压缩后允许近轮再长几句，这样连续几轮可以沿用同一段前缀，方便 DeepSeek 命中缓存。
RECENT_GROW = 16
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


def _plain_messages(history):
    return [
        {"role": item["role"], "content": item["content"]}
        for item in history
        if item.get("role") in {"user", "assistant"} and isinstance(item.get("content"), str)
    ]


def _bytes(messages: list[dict]) -> int:
    return sum(len(item["content"].encode("utf-8")) + 16 for item in messages)


def split_history(history, persisted=None):
    """近轮尽量保持原文追加；只有超窗或超字节时才把更早的话折进摘要。"""
    messages = _plain_messages(history)
    persisted = persisted if isinstance(persisted, dict) else {}
    covered = persisted.get("covered_messages") or 0
    if not isinstance(covered, int) or covered < 0 or covered > len(messages):
        covered = 0

    recent = messages[covered:]
    if (
        covered
        and len(recent) <= RECENT_GROW
        and _bytes(recent) <= RECENT_BYTES
        and persisted.get("summary")
    ):
        # 摘要覆盖范围没变，近轮只追加，前缀保持稳定。
        return messages, messages[:covered], recent

    remaining = RECENT_BYTES
    kept = []
    for item in reversed(messages[-RECENT_MESSAGES:]):
        encoded = len(item["content"].encode("utf-8"))
        if remaining <= 256:
            break
        # 能放下就保留原文，避免每轮裁剪导致前缀变化。
        content = item["content"] if encoded <= remaining - 16 else _clip(item["content"], remaining - 16)
        kept.append({"role": item["role"], "content": content})
        remaining -= len(content.encode("utf-8")) + 16
    recent = list(reversed(kept))
    older = messages[: len(messages) - len(recent)]
    return messages, older, recent


def _summary_message(notes: str, summary_budget: int) -> dict | None:
    if not notes or summary_budget <= 0:
        return None
    return {"role": "user", "content": SUMMARY_HEADER + _clip(notes, summary_budget)}


async def compact_history(history, summarize=None, persisted=None):
    original, older, recent = split_history(history, persisted)
    mode = "recent_clipped" if original != recent else "unchanged"
    notes = None
    summary_budget = 0
    persisted = persisted if isinstance(persisted, dict) else {}
    if older:
        summary_budget = min(SUMMARY_BYTES, estimated_input_tokens(older)
                             - estimated_input_tokens([{"content": SUMMARY_HEADER}]))
        covered = len(older)
        previous_covered = persisted.get("covered_messages") or 0
        previous_summary = str(persisted.get("summary") or "").strip()
        if previous_summary and previous_covered == covered:
            # 旧段没有新增，直接复用已落库摘要，避免每轮重写前缀。
            notes = previous_summary
            mode = "persisted_summary"
        else:
            # 保留首轮任务锚点，也保留后来说过的决定。
            first_user = next((item for item in older if item["role"] == "user"), None)
            newly_aged = older[previous_covered:] if previous_summary and 0 < previous_covered < covered else None
            if newly_aged is not None:
                source = "\n".join(filter(None, [
                    previous_summary,
                    _transcript(newly_aged, SUMMARY_SOURCE_BYTES, 1800),
                ]))
            else:
                tail = [item for item in older if item is not first_user]
                anchor = _transcript([first_user], 600, 480) if first_user else ""
                source = "\n".join(filter(None, [anchor, _transcript(tail, SUMMARY_SOURCE_BYTES - 600, 1800)]))
            if summarize and summary_budget >= 128:
                notes = await summarize(source)
            if notes:
                mode = "folded_summary" if newly_aged is not None else "model_summary"
            else:
                mode = "extractive"
                excerpt_source = newly_aged if newly_aged is not None else [item for item in older if item is not first_user]
                excerpt = _transcript([item for item in excerpt_source if item["role"] == "user"], SUMMARY_BYTES, 480)
                notes = "\n".join(filter(None, [previous_summary if newly_aged is not None else (
                    _transcript([first_user], 600, 480) if first_user else ""
                ), excerpt]))
        summary = _summary_message(notes or "", summary_budget)
        if summary:
            recent.insert(0, summary)
    return recent, {
        "mode": mode,
        "older_messages": len(older),
        "covered_messages": len(older),
        "summary": notes,
        "input_estimate_before": estimated_input_tokens(original),
        "input_estimate_after": estimated_input_tokens(recent),
    }
