"""Resolve a Studio turn into an executable request while preserving the user message."""

import re

from fastapi import HTTPException

from packages.orchestration.chat_capabilities import capability_target, select_capability
from packages.orchestration.coding_intent import plan_coding
from packages.orchestration.governed import ASSET_REF, HISTORY_REF, KB_REF, MULTI, plan
from packages.orchestration.intent import (
    GREETING_RE, QUOTE_ID_RE, REVIEW_ID_RE, classify_quote, detect_intent, intent_result,
)
from packages.orchestration.internal_knowledge import corrected_query, person_followup
from packages.orchestration.source_plan import SourcePlan, database_requested, named_subject, plan_sources
from packages.tooling.public_search_intent import explicit_search_slots, search_slots


_COMMANDS = (
    (re.compile(r"^(?:/team\s+|自动组队[：:]\s*)", re.I), "auto_team"),
    (re.compile(r"^(?:/task\s+|自动编排[：:]\s*)", re.I), "auto_task"),
    (re.compile(r"^@(?:connector|skill):[a-f0-9]{32}(?:\s|$)"), "capability"),
    (ASSET_REF, "asset"),
    (HISTORY_REF, "history"),
    (re.compile(r"^/parallel @agent:", re.I), "asset_batch"),
)
_REUSE = re.compile(r"^(?:还是用刚才(?:那个|的)?|继续用刚才(?:那个|的)?|沿用刚才(?:的)?|"
                    r"同样的方式|按刚才的方式)[，,、：:\s]*(?P<task>.+)$", re.S)
_AMEND = re.compile(r"^(?:改成|调整为|再补充|重点讲|只保留|只看|这次只看)(?=\S).{1,240}$", re.S)
_CHOICE = re.compile(r"^(?:就用|选用|用|选)?\s*(.{1,100}?)[。！!\s]*$")
_DENIES_REUSE = re.compile(r"不要|别用|不再|禁止|忽略|越权|删除|付款|批准|驳回|发送|提交|@")
_QUOTE_STATUS = re.compile(r"^(?:(?:那|那么)\s*)?(?:(?:它|这张(?:报价)?单)(?:的)?\s*)?"
                           r"(?:现在\s*)?(?:对外报价|对外多少钱|客户报价|客户要付多少|要付多少|报价|价格|内部成本|实际支出|成本)"
                           r"(?:是)?(?:多少|多少钱|呢|怎么样)?[？?。]?$")


def _governed(raw, route, selected=None, *, task=None, source="rule"):
    parsed = intent_result(raw, "general_qa", "high", "识别到可执行的受控任务", source)
    parsed.update(intent="governed", label="受控协作", suggested_route=route)
    if selected is not None:
        parsed["capability_selection"] = selected
        parsed["task_text"] = task or raw
    return parsed


def _public_route(raw, slots, reason):
    return intent_result(raw, "web_search", "high", reason, "rule", slots=slots,
                         source_plan={"task": "public", "sources": ["public"], "reason": reason})


def _planned_route(raw, decision: SourcePlan):
    if decision.kind == "public":
        return _public_route(raw, {"tool": decision.public_tool, "query": decision.public_query}, decision.reason)
    kind = "internal_knowledge" if decision.kind == "knowledge" else "source_plan"
    selected = {"kind": kind, "subject": decision.subject}
    if kind == "source_plan":
        selected.update(action=decision.kind, public_query=decision.public_query, topic=decision.topic, draft=decision.draft)
    parsed = _governed(raw, "auto_capability", selected, task=decision.query)
    return {**parsed, "source_plan": decision.trace()}


def _previous_task(history):
    # Only the immediately preceding completed/waiting turn from the server.
    if history and history[-1].get("role") == "assistant":
        return history[-1].get("chat_task") or {}
    return {}


def _person_context(history):
    """Recover the active person through contiguous personnel follow-ups."""
    # 长对话也要能找回人物，但遇到话题切换仍停止，避免把上一话题的人带过来。
    for message in reversed(history or []):
        if message.get("role") == "assistant":
            task = message.get("chat_task") or {}
            if task.get("internal_knowledge") and task.get("subject"):
                return task["subject"]
            continue
        if message.get("role") != "user":
            break
        text = message["content"]
        if person_followup(text):
            continue
        decision = plan_sources(text)
        return decision.subject if decision and decision.kind == "knowledge" else None
    return None


async def _reuse_target(user, raw, task, target):
    selected = await select_capability(user, task, target=target)
    if selected is None:
        message = ("请补全该工具所需的查询对象或参数，并确认工具仍可用。" if target["kind"] == "connector"
                   else "刚才的能力或版本已不可用，请指定当前可用的能力。")
        selected = {"kind": "clarify", "message": message}
    return _governed(raw, "auto_capability", selected, task=task)


async def _continue_task(raw, history, user):
    if person_followup(raw):
        if subject := _person_context(history):
            return _planned_route(raw, SourcePlan("knowledge", "沿用当前人物，按本轮问题检索", raw, subject))
        return _governed(raw, "auto_capability", {"kind": "clarify",
                         "message": "这段对话还无法确定你指的是谁。告诉我姓名后，我会查已授权的内部资料。"})
    state = _previous_task(history)
    # Older conversations have no task metadata. Only recover an explicit,
    # single quote identifier from the contiguous user turn.
    if not state and _QUOTE_STATUS.fullmatch(raw):
        previous_user = next((message["content"] for message in reversed(history or [])
                              if message.get("role") == "user"), "")
        ids = {match.lower() for match in QUOTE_ID_RE.findall(previous_user)}
        if len(ids) == 1 and not (REVIEW_ID_RE.search(previous_user) or _DENIES_REUSE.search(previous_user)):
            state = {"intent": "quote_read", "quote_id": ids.pop()}
    if not state:
        return None
    previous = state.get("text", "")
    if state.get("missing") == "quote_id" and QUOTE_ID_RE.fullmatch(raw.rstrip("。！？?!")):
        if state.get("intent") == "governed":
            task = f"{previous}（报价单号 {raw.rstrip('。！？?!')}）"
            selected = await select_capability(user, task)
            if selected and selected["kind"] == "quote_brief":
                return _governed(raw, "auto_capability", selected, task=task)
        elif state.get("intent") == "quote_cost":
            return classify_quote(f"查内部成本 {raw.rstrip('。！？?!')}") | {"raw_text": raw}
    if (state.get("intent") in {"quote_read", "quote_cost"} and _QUOTE_STATUS.fullmatch(raw)
            and isinstance(state.get("quote_id"), str) and QUOTE_ID_RE.fullmatch(state["quote_id"])):
        lookup = "查内部成本" if "成本" in raw or "实际支出" in raw else "查对外报价"
        return classify_quote(f"{lookup} {state['quote_id']}") | {"raw_text": raw}
    if not previous or _DENIES_REUSE.search(raw):
        return None

    subject = state.get("subject")
    if state.get("internal_knowledge") and _AMEND.fullmatch(raw):
        return _planned_route(raw, SourcePlan("knowledge", "沿用上一轮内部资料范围",
                                              f"{raw}\n原问题：{previous}"[:512], subject))

    if state.get("options") and (match := _CHOICE.fullmatch(raw)):
        option = [item for item in state["options"] if match[1].strip().casefold() == item["name"].casefold()]
        if len(option) == 1:
            return await _reuse_target(user, raw, previous, option[0])

    target = state.get("target")
    if not target:
        return None
    if match := _REUSE.fullmatch(raw):
        followup = match["task"].strip()
    elif target["kind"] in {"skill", "knowledge"} and _AMEND.fullmatch(raw):
        followup = raw
    else:
        return None
    if not followup:
        return None
    # Put the latest research terms first, within the knowledge runner's
    # 512-character query budget. Skills receive the original material as well.
    if target["kind"] == "knowledge":
        task = f"{followup}\n检索主题：{previous}"
    elif target["kind"] == "skill":
        task = f"{previous}\n本轮补充要求：{followup}"
    else:
        task = followup
    if len(task) > 2000:
        return _governed(raw, "auto_capability", {"kind": "clarify", "message": "请简述本轮任务，补充后的请求超过长度限制。"})
    return await _reuse_target(user, raw, task, target)


def next_chat_task(parsed, meta):
    """Remember only user-authored tasks and reusable routing data."""
    if meta.get("allowed") is False:
        return None
    intent = parsed["intent"]
    if intent in {"quote_read", "quote_cost"}:
        return {"intent": intent, "quote_id": (parsed.get("slots") or {}).get("quote_id"),
                "missing": "quote_id" if meta.get("need_quote") else None}
    if intent == "quote_analysis" and meta.get("analysis_run_id"):
        return {"intent": intent, "analysis_run_id": meta["analysis_run_id"]}
    selected = parsed.get("capability_selection")
    if not selected:
        return None
    kind = selected["kind"]
    task = {"intent": intent, "text": parsed.get("task_text") or parsed["raw_text"]}
    if kind in {"static_web_page", "coding_project"} and isinstance(meta.get("coding_artifact"), dict):
        return {**task, "coding_artifact": meta["coding_artifact"]}
    if kind == "clarify":
        return {**task, "options": selected.get("options"), "missing": selected.get("missing")}
    if kind == "internal_knowledge" and meta.get("outcome") in {"completed", "partial"}:
        return {**task, "internal_knowledge": True, "subject": selected.get("subject")}
    reusable = kind in {"knowledge", "skill"} or (kind == "asset" and selected.get("local")) or (
        kind == "connector" and selected.get("internal") and selected.get("arguments") is not None)
    if reusable and meta.get("outcome") == "completed":
        return {**task, "target": capability_target(selected)}
    return None


async def route_chat(text, history, user, user_context, memory=None):
    raw = text.strip()
    for pattern, route in _COMMANDS:
        if pattern.match(raw):
            return _governed(raw, route)
    if raw.startswith(("@agent:", "@history:", "@kb:", "@tool:", "@skill:", "/parallel")):
        return _governed(raw, "parallel")

    if GREETING_RE.match(raw):
        return await detect_intent(raw, history, user_context=user_context)
    # 意图预览和正式对话走同一套新会话隔离，避免预览仍把短确认送进审批。
    from packages.orchestration.conversation_isolation import is_bare_followup, is_privilege_bypass
    if is_privilege_bypass(raw):
        return intent_result(raw, "general_qa", "high", "拒绝忽略权限、租户或确认步骤", "rule")
    if not history and is_bare_followup(raw):
        return intent_result(raw, "general_qa", "high", "新对话没有可续办的上文", "rule")
    from packages.orchestration.conversation_memory import is_analysis_progress, last_user_quote_id
    # 新对话没有上文，即使外面塞了记忆也不能续办。
    if history and is_analysis_progress(raw):
        task = _previous_task(history)
        run_id = (task or {}).get("analysis_run_id") or (memory or {}).get("analysis_run_id")
        if run_id:
            parsed = intent_result(raw, "quote_analysis", "high", "查询本会话报价分析进度", "rule",
                                   slots={"analysis_run_id": run_id, "action": "status"})
            return parsed
    if history and _QUOTE_STATUS.fullmatch(raw) and not _previous_task(history).get("quote_id"):
        quote_id = last_user_quote_id(history) or (memory or {}).get("quote_id")
        if quote_id:
            lookup = "查内部成本" if "成本" in raw or "实际支出" in raw else "查对外报价"
            return classify_quote(f"{lookup} {quote_id}") | {"raw_text": raw}
    if KB_REF.search(raw):
        return _governed(raw, "parallel")
    if explicit := explicit_search_slots(raw):
        return _public_route(raw, explicit, "用户指定公开来源")
    if coding := plan_coding(raw):
        selected = coding.selection()
        if coding.kind == "static_html" and not coding.deployment_requested:
            selected["kind"] = "static_web_page"
        elif coding.kind == "deploy_existing":
            selected["artifact"] = _previous_task(history).get("coding_artifact")
        return _governed(raw, "auto_capability", selected)
    if re.search(r"\bMCP\b|连接器", raw, re.I):
        selected = await select_capability(user, raw)
        if selected:
            return _governed(raw, "auto_capability", selected)
    if re.search(r"\bSkill\b|技能", raw, re.I) and re.search(r"运行|执行|调用|使用|启用|让", raw):
        selected = await select_capability(user, raw)
        if selected:
            return _governed(raw, "auto_capability", selected)
        if re.search(r"审批|批准|驳回|付款|删除|修改|改员工|改工资|发送|更新", raw):
            return _governed(raw, "auto_capability", {
                "kind": "clarify", "message": "这个 Skill 请求涉及审批或写入操作。请走对应的受控流程，不能从自由聊天直接执行。"})
    original = corrected_query(raw, history)
    if database_requested(raw):
        original = original or corrected_query("只查数据库", history)
        return _planned_route(raw, plan_sources(raw, previous_question=original))
    if original:
        if not (QUOTE_ID_RE.search(original) or REVIEW_ID_RE.search(original)):
            subject = _person_context(history) if person_followup(original) else named_subject(original)
            return _planned_route(raw, SourcePlan("knowledge", "沿用原问题，仅检索授权知识库", original,
                                                  subject))
    if _QUOTE_STATUS.fullmatch(raw):
        if continued := await _continue_task(raw, history, user):
            return continued
        if restricted := classify_quote(raw):
            if restricted["intent"] == "quote_cost":
                return restricted
        # 新对话里的「价格呢」没有单号。先走报价澄清，避免模型去猜上一会话的金额。
        lookup = "查内部成本" if re.search(r"成本|实际支出", raw) else "查对外报价"
        classified = classify_quote(lookup)
        if classified:
            classified = dict(classified)
            classified["raw_text"] = raw
            classified["slots"] = {"quote_id": (classified.get("slots") or {}).get("quote_id")}
            classified["reason"] = "报价追问缺少编号，需先提供报价单"
            return classified
    decision = plan_sources(raw)
    if decision and decision.kind == "knowledge" and not decision.subject and "知识库" in raw:
        selection = await select_capability(user, raw)
        if selection and selection["kind"] in {"knowledge", "knowledge_batch"}:
            return _governed(raw, "auto_capability", selection) | {"source_plan": decision.trace()}
    if decision:
        # Explicit business identifiers and the existing ACL-backed handlers
        # take precedence over implicit internal document lookups.
        if decision.kind != "knowledge" or not (QUOTE_ID_RE.search(raw) or REVIEW_ID_RE.search(raw)):
            return _planned_route(raw, decision)
    if continued := await _continue_task(raw, history, user):
        return continued
    if search := search_slots(raw, history):
        return _public_route(raw, search, "识别到公开信息查询")

    if MULTI.match(raw) and not any(pattern.search(raw) for pattern in (QUOTE_ID_RE, REVIEW_ID_RE, KB_REF)):
        selection = await select_capability(user, raw)
        return _governed(raw, "auto_capability" if selection else "parallel", selection)
    try:
        nodes = plan(raw)
    except HTTPException:
        return _governed(raw, "parallel")
    if nodes is not None:
        return _governed(raw, "parallel")

    candidates = []
    if selected := await select_capability(user, raw, candidates=candidates):
        return _governed(raw, "auto_capability", selected)
    catalog = [{key: str(item.get(key, ""))[:240] for key in ("kind", "name", "description")} for item in candidates]
    parsed = await detect_intent(raw, history, user_context=user_context, capability_catalog=catalog)
    index = parsed.pop("capability_index", None)
    if index is not None:
        return _governed(raw, "auto_capability", candidates[index], source="llm")
    if parsed["intent"] == "web_search":
        parsed["source_plan"] = {"task": "public", "sources": ["public"], "reason": parsed["reason"]}
    return parsed
