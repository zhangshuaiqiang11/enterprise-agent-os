"""Explicit review slots and actions. Never infer a write from an LLM reply."""
import re

REVIEW_ID = re.compile(r"(?<![A-Za-z0-9_-])review-\d+(?![A-Za-z0-9_-])", re.I)
_SELECT = re.compile(r"选择审批流程\s+(review-\d+)\s+([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})[。！!]?\s*", re.I)
_CHOOSE_INDEX = re.compile(r"选择第\s*([1-9][0-9]?)\s*条[。！!]?\s*")
_CONFIRM_SHORT = re.compile(r"确认\s*(批准|驳回)[。！!]?\s*")
_CONFIRM = re.compile(r"确认\s*(批准|驳回)\s+(review-\d+)[。！!]?\s*", re.I)
_ACTION = re.compile(r"(?:请|帮我|请帮我)?\s*(批准|驳回)\s*(?:这张单|这条单|这张审批单|这个审批|review-\d+)?[。！!]?\s*", re.I)
_FOLLOWUP = re.compile(r"(?:这张单|这个审批|这张审批单|它)?\s*(?:现在)?(?:什么状态|状态如何|有结果了吗|处理了吗|审批进度)[？?。]?\s*")


def review_slots(text: str, history: list[dict] | None = None) -> dict:
    indexed = _CHOOSE_INDEX.fullmatch(text.strip())
    if indexed:
        return {"review_id": None, "action": "select_index", "selected_index": int(indexed[1])}
    short_confirm = _CONFIRM_SHORT.fullmatch(text.strip())
    if short_confirm:
        return {"review_id": None, "action": "approve" if short_confirm[1] == "批准" else "reject"}
    ids = list(dict.fromkeys(x.lower() for x in REVIEW_ID.findall(text)))
    if len(ids) > 1:
        return {"review_id": None, "ambiguous": True, "action": "read"}
    review_id = ids[0] if ids else None
    if not review_id and (_ACTION.fullmatch(text.strip()) or _FOLLOWUP.fullmatch(text.strip())):
        # Resolve only within the contiguous review conversation. Stop at a topic change.
        # Assistant examples and external tool results can never supply resource identifiers.
        for msg in reversed(history or []):
            if msg.get("role") != "user":
                continue
            prev = str(msg.get("content") or "").strip()
            previous_ids = set(x.lower() for x in REVIEW_ID.findall(prev))
            if len(previous_ids) == 1:
                review_id = previous_ids.pop()
                break
            if previous_ids or not (_ACTION.fullmatch(prev) or _FOLLOWUP.fullmatch(prev)
                                    or _CHOOSE_INDEX.fullmatch(prev) or _CONFIRM_SHORT.fullmatch(prev)):
                break
    selection = _SELECT.fullmatch(text.strip())
    if selection:
        return {"review_id": review_id, "action": "read", "selected_thread_id": selection[2].lower()}
    confirmed = _CONFIRM.fullmatch(text.strip())
    action = _ACTION.fullmatch(text.strip())
    return {"review_id": review_id, "action": (
        ("approve" if confirmed[1] == "批准" else "reject") if confirmed else
        ("request_approve" if action[1] == "批准" else "request_reject") if action else "read"
    )}


def is_review_followup(text: str, history: list[dict] | None) -> bool:
    if _CHOOSE_INDEX.fullmatch(text.strip()):
        # Ordinals are generic UI language. Only claim the review route when
        # recent user evidence actually identifies a review conversation.
        return bool(review_slots("现在什么状态", history)["review_id"])
    if _CONFIRM_SHORT.fullmatch(text.strip()):
        return True
    return bool(review_slots(text, history)["review_id"] and (
        _ACTION.fullmatch(text.strip()) or _FOLLOWUP.fullmatch(text.strip())
    ))
