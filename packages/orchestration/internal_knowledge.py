"""Answer internal factual questions from authorized, published knowledge."""

import asyncio
import re

from fastapi import HTTPException

from packages.knowledge.person_evidence import field_overview, person_field
from packages.orchestration.chat_progress import progress_step


_PERSON = re.compile(
    r"^(?:(?:请|帮我|麻烦|想知道)\s*)?(?:(?:根据|基于)(?:我上传的|上传的|公司|企业|内部)?(?:内部)?(?:文件|文档|资料|知识库|RAG)(?:里|中)?[，,\s]*(?:回答|核实|查找|检索|查询)?\s*|"
    r"(?:从|在)(?:我的|公司|上传的|我上传的)?(?:知识库|内部资料|内部文件|公司文件|企业文件|文档|数据库|RAG(?:资料|知识库|文档)?)(?:里|中)?(?:查一下|查查|核实|回答)?\s*|"
    r"(?:从|在)?(?:本|当前)租户授权(?:的)?(?:文档|资料|文件)(?:里|中)?(?:找出|查一下|查查|核实|回答)?\s*)?"
    r"(?:(?:查一下|查查|查|看看|关于)\s*)?(?:(?:最近|近期|之前|以前)\s*)?"
    r"(?P<subject>[\u4e00-\u9fff]{2,4}?|[A-Z][A-Za-z'-]{1,24}(?:\s+[A-Z][A-Za-z'-]{1,24}){1,3})\s*(?:最近|近期|现在)?\s*"
    r"(?P<question>(?:是谁|现在做什么|在做什么|做过|做了|参与|负责|主导|擅长|会|懂|掌握|熟悉|精通|具备|"
    r"有哪些|有什么|是什么岗位|是什么职位|是什么职务|在哪个|哪位|的(?:(?:AI|人工智能|研发|软件)?项目|履历|简历|"
    r"经历|个人介绍|工作|岗位|职务|职位|研究|职责|背景|团队|最新动态|技术|专业技能|技能|分工)).*)$",
)
_WORK_FACT = re.compile(r"项目|经历|履历|简历|经验|工作|研究|岗位|职务|职位|职责|团队|擅长|背景|是谁|在哪个|介绍|动态|新消息")
_SCOPE_ONLY = re.compile(r"^(?:(?:奇怪了|对|对的|对呀)[，,。\s]*)?(?:请)?(?:我说的是|我问的是|我是说|我是问|"
                         r"从|去|在|就查|查|只看|只查|指的是|用)\s*(?:我的|公司)?(?:知识库|内部资料|数据库)"
                         r"(?:里面|里边|里|中的|中|里的|里面的|里的资料|内部的)?(?:的|查|找|搜|看看|就行|吧)?[。！!？?\s]*$")
_NO_IMPLICIT = re.compile(r"不要查|别查|别搜|不联网|别用|不用查|不要用|请勿|假设|编造|删除|批准|发送|修改|密码|密钥|身份证")
_NOT_SUBJECT = {"最近", "今天", "昨天", "个人", "目前", "之前", "团队", "公司", "这个", "哪个", "他们", "那他", "那她", "我们", "你们"}
_PROJECT_LIST = re.compile(r"(?:做过|做了|有哪些|参与过|负责过|主导过|项目经历|项目经验).*项目|项目经历|项目经验")
_SECTION = re.compile(r"^\s*(?:项目经历|项目经验)\s*$")
_PROJECT_HEADER = re.compile(r"^\s*(.{3,90}?)\s{2,}(\S[^\n]*?)\s{2,}(\d{4}[.年/-]\d{1,2}月?\s*[-–—至]\s*(?:\d{4}[.年/-]\d{1,2}月?|至今))\s*$")
_PERSON_FOLLOWUP = re.compile(
    r"^(?:那|另外)?\s*(?:他|她|这位(?:同事|工程师)?|这个人)\s*"
    r"(?:还|具体|主要|分别|在里面|在项目里|最近|近期|这周|本周|现在|今天|都|曾经|最)*\s*"
    r"(?:负责|做过|做了|做什么|参与|主导|有哪些|有什么|是什么|在哪儿|会|懂|用|熟悉|精通|掌握|具备|擅长|"
    r"的(?:主要|具体)?(?:技术|专业技能|技能|职责|分工|工作|项目|经历|简历|履历|背景)).{0,110}[？?。]?$|"
    r"^(?:(?:这些|上述|刚才的)项目(?:分别)?(?:做了多久|持续多久|各自多久)|"
    r"(?:简历|资料)(?:里|中)(?:提到|列出|写到)的(?:技术|项目|经历|职责)(?:有哪些|是什么|分别是什么))[？?。]?$"
)
_BARE_ASPECT = re.compile(r"^(?:那|另外)?\s*(?:技术栈|技术能力|技术方面|专业技能|技能|工作职责|主要分工|主要职责|岗位职责)"
                          r"(?:怎么样|是什么|有哪些|是什么样的|呢|方面|怎么样呢)?[？?。]?$")
_MAX_SOURCES = 6


def person_request(text):
    if len(text) > 512 or _NO_IMPLICIT.search(text):
        return None
    match = _PERSON.fullmatch(text.strip())
    if match and match["subject"] not in _NOT_SUBJECT and (
            _WORK_FACT.search(match["question"]) or person_field(match["question"])):
        return match["subject"]
    return None


def corrected_query(raw, history):
    """Source-only correction refers to the adjacent user question, not assistant text."""
    if not _SCOPE_ONLY.fullmatch(raw):
        return None
    prompts = (m["content"].strip() for m in reversed(history or []) if m.get("role") == "user")
    previous = next((text for text in prompts if not _SCOPE_ONLY.fullmatch(text)), "")
    if not previous or len(previous) > 512 or _NO_IMPLICIT.search(previous):
        return None
    if previous.startswith(("@", "/")) or not re.search(r"[？?]|哪些|什么|怎么|多少|查|找|看|列出|总结|整理", previous):
        return None
    return previous


def person_followup(text):
    return bool(not _NO_IMPLICIT.search(text) and (_PERSON_FOLLOWUP.fullmatch(text) or _BARE_ASPECT.fullmatch(text)))


def _render(str_value):
    # This content is displayed as evidence. Disable Markdown links and HTML in it.
    str_value = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)", "［联系方式略］", str_value)
    return str_value.translate(str.maketrans("[]<>\\`*#_|", "［］＜＞＼｀＊＃＿｜"))


def _project_lines(hits):
    sections = set()
    items = {}
    for hit in sorted(hits, key=lambda h: (h["document_id"], h["index"])):
        doc = hit["document_id"]
        for line in hit["text"].splitlines():
            if _SECTION.fullmatch(line):
                sections.add(doc)
            if doc in sections and re.fullmatch(r"\s*(?:教育经历|教育背景|自我评价|专业技能)\s*", line):
                sections.discard(doc)
            if doc in sections and (match := _PROJECT_HEADER.fullmatch(line)):
                items.setdefault((doc, match[1]), (match[2], match[3], hit))
    return items


def _result_text(results, text, subject):
    latest = text.split("\n原问题：", 1)[0]
    field = person_field(latest) if subject else None
    headed = bool(subject and _PROJECT_LIST.search(latest))
    lines = []
    if subject and len({(hit["document_id"], hit["version"]) for source in results for hit in source["hits"]}) > 1:
        lines.append("找到多份提到该姓名的资料。请按来源核对人员归属。")
    for matched in results:
        answer, hits = matched["answer"], matched["hits"]
        if not hits:
            continue
        if field:
            label = "简历及资料中列出的专业技能" if field == "skills" else "资料中记载的主要职责"
            lines.append(label)
            seen = set()
            limit = 9 if field == "skills" else 4
            for hit in sorted(hits, key=lambda h: (h["document_id"], h["index"])):
                for entry in hit["text"].splitlines():
                    if entry and entry not in seen and len(seen) < limit:
                        seen.add(entry)
                        lines.append(f"- {_render(entry[:250])}（{_render(hit['filename'])} · "
                                     f"v{hit['version']} · 第 {hit['page']} 页）")
            continue
        if subject and latest.strip().rstrip("。！？?!") == subject:
            seen = set()
            for hit in hits:
                if hit["document_id"] not in seen:
                    lines.append(f"- 提到「{_render(subject)}」的资料：{_render(hit['filename'])} · "
                                 f"v{hit['version']} · 第 {hit['page']} 页")
                    seen.add(hit["document_id"])
            continue
        if headed:
            projects = _project_lines(hits)
            if projects:
                lines.append("资料中列出的项目经历")
                for (_, title), (role, period, hit) in projects.items():
                    lines.append(f"- {_render(title)} · {_render(role)} · {period}"
                                 f"（{_render(hit['filename'])} · v{hit['version']} · 第 {hit['page']} 页）")
                continue
        # Show extractive evidence with its original citation numbers.
        lines.append(_render(answer))
        lines.extend(f"［{i}］ {_render(hit['filename'])} · v{hit['version']} · 第 {hit['page']} 页"
                     for i, hit in enumerate(hits, 1))
    return "\n".join(lines)


def _supports_internal_topic(text, hit):
    evidence = str(hit["filename"]) + " " + str(hit["text"])
    if re.search(r"报销.*(?:制度|规定|流程|办法)", text):
        return "报销" in evidence and bool(re.search(r"制度|规定|流程|办法", evidence))
    if re.search(r"(?:公司|企业|内部).{0,15}(?:新闻|公告|动态)", text) and not person_request(text):
        return bool(re.search(r"公告|新闻|通报|通知|动态|要闻", evidence))
    return True


async def lookup(user, text, subject):
    from apps.admin_api.routers.libraries import Query, search_library
    from packages.database.session import SessionLocal
    from packages.governance.asset_runtime import check_refs, fresh
    from packages.orchestration.chat_capabilities import knowledge_targets
    from packages.storage.object_store import get_object_store

    question = text.split("\n原问题：", 1)[0] if subject else text
    field = person_field(question) if subject else None
    overview = bool(subject and field and field_overview(question, subject, field))
    # Historical queries may contain an appended original question. For a
    # typed personnel field, rank only against the current question.
    query = question if field else text
    if field == "skills":
        query += " 专业技能 技术栈"
    elif field == "responsibilities":
        query += " 工作职责 工作内容 负责"
    actor = await fresh(user)
    async with SessionLocal() as db:
        targets = await knowledge_targets(db, actor)
    if not targets:
        return "当前账号没有可检索的内部知识资料。请核对资料是否已发布并授权。", {
            "source": "governed", "outcome": "stopped", "error_code": "NO_AUTHORIZED_KNOWLEDGE",
            "lookup_state": "no_access"}
    targets.sort(key=lambda row: (not (subject and subject.casefold() in row["name"].casefold()), row["name"], row["id"]))
    limited = len(targets) > _MAX_SOURCES
    semaphore = asyncio.Semaphore(2)

    async def retrieve(target):
        async with semaphore, SessionLocal() as db:
            try:
                with progress_step("knowledge", "检索已授权的已发布资料"):
                    options = Query(query=query[:512], top_k=16 if subject else 4, recall_k=32,
                                    mode="keyword", generate=False)
                    async with asyncio.timeout(8):
                        result = await search_library(target["id"], options, db, actor, get_object_store(),
                                                      subject=subject, person_field=field, field_overview=overview)
            except HTTPException as exc:
                # Empty unpublished libraries are in the catalog but supply no evidence.
                if exc.status_code == 409 and exc.detail == "请先发布至少一份可访问的文档":
                    return None, False
                return None, True
            except TimeoutError:
                return None, True
            return (target, result), False

    with progress_step("knowledge.scope", "在授权知识库中寻找证据") as step:
        replies = await asyncio.gather(*(retrieve(target) for target in targets[:_MAX_SOURCES]))
        partial = limited or any(failed for _, failed in replies)
        if partial:
            step["status"] = "partial"
    results, refs = [], []
    for matched, _ in replies:
        if matched:
            target, result = matched
            hits = [hit for hit in result["hits"] if _supports_internal_topic(text, hit)]
            if len(hits) != len(result["hits"]):
                from packages.knowledge.pipeline import _answer
                result = {**result, "hits": hits, "answer": _answer(text, hits)}
            if result["hits"]:
                results.append(result)
                refs.append({"kind": "kb", "id": target["id"], "versions": {
                    h["document_id"]: h["version"] for h in result["hits"]}})
    if refs:
        with progress_step("auth.resource", "复核证据授权和版本"):
            current = await fresh(actor)
            async with SessionLocal() as db:
                await check_refs(db, current, refs)
        answer = _result_text(results, text, subject)
    elif partial:
        answer = "本轮已尝试查内部知识库，部分资料源未完成检索，暂未取得可核实的证据。"
    elif field:
        label = "专业技能" if field == "skills" else "主要职责"
        answer = f"已检索当前可访问的已发布资料，暂未找到能支持该人员{label}的证据。"
    else:
        answer = "已检索当前可访问的已发布资料，暂未找到能支持这个问题的证据。"
    if partial and refs:
        answer += "\n部分资料源未完成检索。以上内容来自已返回的授权证据。"
    return answer, {"source": "governed", "outcome": "partial" if partial else "completed",
                    "governance_refs": refs, "result_count": sum(len(result["hits"]) for result in results),
                    "lookup_state": "partial" if partial else ("ready" if results else "no_evidence"),
                    "rag": {"sources_attempted": len(replies), "sources_with_hits": len(results),
                            "coverage_limited": limited}}
