"""Select chat capabilities from the caller's current, authorized catalog."""

import json
import re

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from sqlalchemy import select

from packages.database.session import SessionLocal
from packages.governance import assets, connectors, custom_skills
from packages.governance.asset_models import AgentAsset
from packages.governance.platform_models import CapabilityRegistration, CustomSkill
from packages.knowledge import library_access
from packages.knowledge.library_models import Library
from packages.orchestration.governed import identifiers
from packages.orchestration.intent import QUOTE_ID_RE, REVIEW_ID_RE


_ACTION = re.compile(r"查|搜|看|找|读|读取|问|检索|回答|核对|汇总|总结|梳理|起草|生成|执行|运行|调用|用|请|分析|讲了|有哪些|是什么|多少|怎么|润色|改写|整理|提取|翻译|分工|写|准备|编写|拟|制作|归纳")
_EXPLAIN = re.compile(r"^(?:请问|请)?(?:解释|介绍|举例|演示|什么是|何谓)|(?:怎么|如何|能否|是否)(?:使用|调用|接入|注册|配置|新建)|^(?:MCP|A2A|RAG|Skill|子代理)\s*(?:是?什么|有啥用)[？?]?$", re.I)
_NO_AUTOMATION = re.compile(r"不要|别用|(?<!分)别查|不许|不用|禁止|无需|不调用|不查询|提交|审批通过|批准|驳回|付款|删除|修改|发送|请假|授权给|更新数据库")
_LIBRARY = re.compile(r"知识库|资料库|内部文档|我(?:的|上传的)简历|RAG\b", re.I)
_SKILL = re.compile(r"(?:Skill\b|技能)", re.I)
_AGENT = re.compile(r"子代理|子智能体|(?:sub\s*)?agents?\b|智能体", re.I)
_CONNECTOR = re.compile(r"MCP\b|A2A\b|连接器|注册工具", re.I)
_TOOL_CHOICE = re.compile(r"自动(?:选择|挑选|匹配|发现).{0,8}(?:工具|能力)|(?:选|挑|找)(?:一个|个)?合适的工具|工具由你选")
_QUOTE_BRIEF = re.compile(r"报价(?:简报|摘要|简述|邮件草稿|说明摘要|邮件摘要)|"
                          r"(?:起草|撰写|生成|整理|编写|准备|拟定|制作|归纳|写).{0,20}(?:客户|对外)?报价(?:说明|邮件|摘要|简报|简述)")
_SKILL_ACTION = re.compile(r"梳理|提取|润色|翻译|改写|汇总|总结")


def _mentions(text, name):
    name = re.sub(r"^(?:\[验收示例\]\s*|示例\s*[·：:]\s*)", "", name.strip())
    short = re.sub(r"(?:知识库|资料库|助手|子代理|Agent|Skill|技能)$", "", name, flags=re.I).strip()
    aliases = [name, short, short.split("·", 1)[0].strip()]
    for alias in aliases:
        if len(alias) < 2 or alias in {"知识库", "资料", "问答", "公开搜索", "搜索", "查询"}:
            continue
        token = re.escape(alias)
        if alias.isascii():
            token = rf"(?<![a-zA-Z0-9_@]){token}(?![a-zA-Z0-9_:])"
        if re.search(token, text, re.I):
            return True
    return False


def _skill_mentions(text, name):
    if _mentions(text, name):
        return True
    action = _SKILL_ACTION.search(name)
    if not action or action[0] not in text:
        return False
    subject = (name[:action.start()] + name[action.end():]).strip()
    if len(subject) < 2:
        return False
    if subject in text:
        return True
    return (re.fullmatch(r"[\u4e00-\u9fff]{4}", subject) is not None
            and subject[:2] in text and subject[2:] in text)


def _connector_arguments(row, text):
    schema = row.definition["schema"]
    arguments = {}
    # JSON, when provided, stays data and is validated against the operator-approved schema.
    if match := re.search(r"\{.*\}\s*[。！!？?]?\s*$", text, re.S):
        try:
            arguments = json.loads(match[0].rstrip(" 。！!？?"))
        except ValueError:
            return None
    else:
        resource = {"quote_id": identifiers(QUOTE_ID_RE, text), "review_id": identifiers(REVIEW_ID_RE, text)}
        for name in schema.get("properties", {}):
            if name in resource and len(resource[name]) == 1:
                arguments[name] = resource[name][0]
            elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                match = re.search(rf"(?<![\w.]){name}\s*[=:：]\s*([^，。；;\s]+)", text)
                if match:
                    arguments[name] = match[1]
        required = schema.get("required", [])
        if not arguments and required in (["query"], ["text"], ["topic"]):
            prefix = re.search(rf"{re.escape(row.capability)}\s*[：:]\s*(.+)$", text, re.I)
            if prefix:
                arguments[required[0]] = prefix[1].strip()
    if not isinstance(arguments, dict) or not Draft202012Validator(schema).is_valid(arguments):
        return None
    return arguments


def capability_target(item):
    """The identity and revision to recheck, without previous call arguments."""
    return {key: item[key] for key in ("kind", "id", "name", "version", "digest") if key in item}


async def knowledge_targets(db, user):
    if not library_access.can_search(user.permissions):
        return []
    identities = await library_access.subjects(db, user)
    bases = await db.scalars(select(Library).where(Library.tenant_id == user.tenant_id, ~Library.removed))
    targets = []
    for base in bases:
        access = library_access.scope(base, user, identities)
        if access.whole or access.granted:
            targets.append({"kind": "knowledge", "id": base.id, "name": base.name})
    return targets


async def select_capability(user, text, *, candidates=None, target=None):
    """Match local tasks and named capabilities before general model classification."""
    if not target and (not _ACTION.search(text) or _NO_AUTOMATION.search(text) or _EXPLAIN.search(text)):
        return None
    if not target and _QUOTE_BRIEF.search(text):
        ids = identifiers(QUOTE_ID_RE, text)
        if len(ids) != 1 or REVIEW_ID_RE.search(text):
            return {"kind": "clarify", "missing": "quote_id",
                    "message": "请给一个报价单号，例如「根据 quote-001 起草客户报价摘要」。"}
        return {"kind": "quote_brief", "id": ids[0]}

    is_library = bool(_LIBRARY.search(text))
    is_skill = bool(_SKILL.search(text))
    is_agent = bool(_AGENT.search(text))
    choosing_tool = bool(_TOOL_CHOICE.search(text))
    is_connector = choosing_tool or bool(_CONNECTOR.search(text))
    narrow = is_library or is_skill or is_agent or is_connector
    if target:
        narrow = True
        is_library = target["kind"] == "knowledge"
        is_agent = target["kind"] == "asset"
        is_skill = target["kind"] == "skill"
        is_connector = target["kind"] == "connector"
    matched = []
    libraries = []
    available = []
    async with SessionLocal() as db:
        if is_library or not narrow:
            libraries = await knowledge_targets(db, user)
            library_text = re.sub(r"我(?:的|上传的)简历", "个人简历", text)
            exact = [item for item in libraries if item["name"] in library_text]
            matched.extend(exact or [item for item in libraries if _mentions(library_text, item["name"])])
            if is_library or target:
                available.extend(libraries)

        if is_agent or not narrow:
            ids = (await db.scalars(select(AgentAsset.agent_id).where(AgentAsset.tenant_id == user.tenant_id))).all()
            for agent_id in ids:
                try:
                    _, release, _ = await assets.authorized_release(db, user, agent_id)
                except HTTPException:
                    continue
                definition = assets.config(release)
                local = not (definition.model or definition.connector_ids or any(t.startswith("public_") for t in definition.tools))
                item = {"kind": "asset", "id": agent_id, "version": release.version, "name": definition.name,
                        "local": local, "description": definition.description}
                if local:
                    available.append(item)
                if (local or is_agent) and _mentions(text, definition.name):
                    matched.append(item)

        if is_skill or not narrow or is_library:
            skills = (await db.scalars(select(CustomSkill).where(CustomSkill.tenant_id == user.tenant_id,
                                                                  CustomSkill.enabled.is_(True)))).all()
            for skill in skills:
                if custom_skills.allowed(skill, user):
                    item = {"kind": "skill", "id": skill.id, "digest": custom_skills.digest(skill),
                            "name": skill.name, "description": skill.description}
                    available.append(item)
                    if _skill_mentions(text, skill.name):
                        matched.append(item)

        if is_connector or not narrow:
            rows = (await db.scalars(select(CapabilityRegistration).where(CapabilityRegistration.tenant_id == user.tenant_id,
                                                                            CapabilityRegistration.enabled.is_(True)))).all()
            for row in rows:
                named = _mentions(text, row.capability)
                if not connectors.allowed(row, user) or not (named or candidates is not None or target):
                    continue
                try:
                    current, provider = await connectors.get_allowed(db, row.id, user, row.digest)
                except HTTPException:
                    continue
                if not provider.internal_agent and not is_connector:
                    continue
                item = {"kind": "connector", "id": current.id, "digest": current.digest,
                        "name": current.capability, "arguments": _connector_arguments(current, text),
                        "internal": bool(provider.internal_agent), "description": current.definition.get("description", "")}
                if item["internal"] and item["arguments"] is not None:
                    available.append(item)
                if named:
                    matched.append(item)

    if target:
        return next((item for item in available if capability_target(item) == target), None)
    skill_matches = [item for item in matched if item["kind"] == "skill"]
    if len(skill_matches) == 1:
        return skill_matches[0]
    if not matched and is_skill:
        return {"kind": "clarify", "message": "没有匹配到当前租户已启用且你有权使用的 Skill。请确认 Skill 名称或权限。"}
    if not matched and is_library:
        return {"kind": "internal_knowledge"} if libraries else {
            "kind": "clarify", "message": "当前账号没有可访问的知识库。请核对知识库授权。"}
    if len(matched) == 1:
        return matched[0]
    if len(matched) > 1:
        if all(item["kind"] == "asset" and item["local"] for item in matched) and len(matched) <= 3 and re.search(r"分别|并行|同时|各自", text):
            return {"kind": "asset_batch", "items": matched}
        if len(matched) <= 3 and all(item["kind"] == "knowledge" for item in matched) and re.search(r"全部|所有|分别|同时|都查", text):
            return {"kind": "knowledge_batch", "items": matched}
        names = "、".join(dict.fromkeys(item["name"] for item in matched[:6]))
        options = [capability_target(item) for item in matched[:6] if item in available]
        suffix = "直接回复要用的名称即可。" if len(options) == len(matched) else "请在本轮写明目标能力和任务。"
        return {"kind": "clarify", "options": options, "message": f"有多个可用能力：{names}。{suffix}"}
    if is_library:
        return {"kind": "clarify", "message": "当前账号没有可访问的知识库。请核对知识库授权。"}
    if is_agent and re.search(r"组队|分工|多个|分别|并行|一起|协作", text):
        return {"kind": "team"}
    if is_connector and (choosing_tool or re.search(r"编排|自动选|找合适|发现|组合", text)):
        return {"kind": "connector_plan"}
    if candidates is not None and available:
        terms = set(re.findall(r"[a-z0-9_]{2,}|[\u4e00-\u9fff]{2}", text.lower()))

        def relevance(item):
            description = (item["name"] + " " + item.get("description", "")).lower()
            return (-sum(term in description for term in terms), item["name"], item["id"])

        candidates.extend(sorted(available, key=relevance)[:12])
        return None
    if is_agent or is_connector or is_skill:
        return {"kind": "clarify", "message": "没有匹配到可用的已授权能力。请写明要用的 Agent、Skill 或工具名称。"}
    return None


async def call_connector(user, connector_id, arguments, expected=None):
    from packages.governance.asset_runtime import check_refs, fresh
    from packages.orchestration.chat_progress import progress_step

    user = await fresh(user)
    async with SessionLocal() as db:
        row, provider = await connectors.get_allowed(db, connector_id, user, expected)
        refs = [{"kind": "connector", "id": row.id, "digest": row.digest}]
        refs.extend(connectors.resource_refs(provider, row.capability, arguments))
        with progress_step("connector", "调用已授权的注册能力"):
            data = await connectors.call(db, user, row.id, arguments, row.digest)
    user = await fresh(user)
    async with SessionLocal() as db:
        await check_refs(db, user, refs)
    return json.dumps(data, ensure_ascii=False, indent=2), {"source": "governed", "governance_refs": refs, "outcome": "completed"}


async def call_skill(user, skill_id, task, expected=None):
    from packages.governance.asset_runtime import check_refs, fresh, run_custom_skill
    from packages.orchestration.chat_progress import progress_step

    user = await fresh(user)
    async with SessionLocal() as db:
        skill = await custom_skills.get(db, user, skill_id, expected)
        instructions = skill.instructions
        refs = [{"kind": "custom_skill", "id": skill.id, "digest": custom_skills.digest(skill)}]
    with progress_step("skill", "执行已授权的 Skill"):
        answer = await run_custom_skill(user, task, instructions)
    user = await fresh(user)
    async with SessionLocal() as db:
        await check_refs(db, user, refs)
    return answer, {"source": "governed", "governance_refs": refs, "outcome": "completed"}


async def execute_selection(user, text, selected, request_id):
    from packages.governance import team_planner, workflows
    from packages.governance.asset_runtime import fresh, invoke, invoke_batch, metrics, run_connector_plan, run_nodes
    from packages.orchestration.chat_progress import progress_step
    from packages.orchestration.governed import Node

    kind = selected["kind"]
    if kind == "internal_knowledge":
        from packages.orchestration.internal_knowledge import lookup
        return await lookup(user, text, selected.get("subject"))
    if kind == "clarify":
        return selected["message"], {"source": "governed", "need_scope": True}
    if kind == "connector" and selected["arguments"] is not None:
        return await call_connector(user, selected["id"], selected["arguments"], selected["digest"])
    if kind == "skill":
        return await call_skill(user, selected["id"], text, selected["digest"])
    if kind == "asset":
        output = await invoke(user, selected["id"], text, request_id, expected_version=selected["version"],
                              local_only=selected["local"])
        return output["summary"], {"source": "governed", "governance_refs": output["governance_refs"],
                                   "execution": output["execution"], "outcome": output["outcome"]}
    if kind == "asset_batch":
        result, refs, answer = await invoke_batch(user, [(item["id"], text) for item in selected["items"]], request_id)
    elif kind == "team":
        result, refs, answer = await team_planner.run_team(user, text, request_id)
    elif kind in {"connector", "connector_plan"}:
        actor = await fresh(user)
        with progress_step("planner", "规划已授权的只读连接器"):
            if kind == "connector":
                async with SessionLocal() as db:
                    await connectors.get_allowed(db, selected["id"], actor, selected["digest"])
                plan = await workflows.semantic_plan(actor, text, [selected["id"]])
            else:
                plan = await workflows.discover_plan(actor, text)
        expected = {task.id: selected["digest"] for task in plan.tasks} if kind == "connector" else None
        result, refs, answer = await run_connector_plan(actor, plan, expected_pins=expected)
        return answer, {"source": "governed", "workflow_run_id": result["workflow_run_id"],
                        "governance_refs": refs, "execution": metrics(result), "outcome": result["status"]}
    else:
        if kind == "quote_brief":
            from packages.governance.asset_contract import skill_digest
            nodes = [Node("n1", "get_quote", selected["id"]), Node("n2", "quote-brief", "", ("n1",))]
            digest = skill_digest()
        else:
            items = [selected] if kind == "knowledge" else selected["items"]
            nodes = [Node(f"n{index}", "knowledge", item["id"]) for index, item in enumerate(items, 1)]
            digest = None
        result, refs, answer = await run_nodes(user, text, nodes, digest=digest, request_id=request_id)
    return answer, {"source": "governed", "governance_refs": refs, "execution": metrics(result), "outcome": result["status"]}
