"""Decide where a chat request may obtain evidence before selecting tools."""

import re
from dataclasses import dataclass
from typing import Literal

from packages.orchestration.internal_knowledge import person_request


@dataclass(frozen=True)
class SourcePlan:
    kind: Literal["database", "knowledge", "public", "draft", "mixed", "scope_required"]
    reason: str
    query: str = ""
    subject: str | None = None
    public_query: str | None = None
    public_tool: str = "public_web_search"
    topic: str | None = None
    draft: bool = False

    def trace(self):
        sources = {"database": ["database"], "knowledge": ["knowledge"], "public": ["public"],
                   "draft": ["knowledge"], "mixed": ["knowledge", "public"] if self.public_query else ["knowledge"],
                   "scope_required": []}
        return {"task": self.kind, "sources": sources[self.kind], "reason": self.reason}


_DB_PREFIX = re.compile(r"^(?:请|帮我|请帮我)?\s*(?:(?:只|仅)?(?:查|查询|用)(?:企业|业务)?数据库|"
                        r"(?:只|仅)?(?:从|在)(?:企业|业务)?数据库(?:里|中)?(?:查一下|查询|查|统计)?|数据库查询)"
                        r"\s*[：:，,]?\s*", re.I)
_DB_ONLY = re.compile(r"^(?:(?:我说的是|我问的是|我指的是|只查|仅查|查|只用|用|从|在)\s*)"
                      r"(?:企业|业务)?数据库(?:里面|里|中的|中)?(?:的|查|就行)?"
                      r"(?:[，,\s]*(?:不查|不用|不要查)知识库)?[。！!？?\s]*$")
_NO_WEB = re.compile(r"(?:不|不要|别|不许|禁止)(?:上网|联网|出网)|(?:不要|别|不用|无需)(?:查|搜|用|参考)?(?:公开|外部|公网|网上)|"
                     r"(?:只|仅)(?:查|用|看|参考)(?:公司)?(?:内部|知识库)")
_CORP = re.compile(r"公司内部|企业内部|本(?:公司|部门|团队)|我(?:们)?司|我们(?:的)?(?:公司|部门|团队|项目|制度|客户)|"
                   r"(?:^|[，,、\s]|(?:查|看)(?:一下)?)(?:公司|企业|部门|团队)(?:的|最近|近期|现在|今年|有哪些|有没有)|"
                   r"内部(?:资料|数据|制度|文档|文件|项目|新闻|公告|成本|流程|规定|方案|报销|采购|研发|客服|合同|人事)|"
                   r"(?:公司|企业)(?:文件|文档|资料|知识库|报销制度|报销规定|内部通知|员工手册)|"
                   r"(?:本|当前)租户授权(?:的)?(?:文档|资料|文件)|上传的内部文件|内部\s*RAG(?:资料|知识库|文档)?|内部知识库|我的简历")
_INTERNAL_PREFIX = re.compile(r"^(?:请|帮我|请帮我)?\s*(?:只|仅)?(?:查|搜索|查询|用|从|在|根据|基于)?"
                              r"(?:本租户授权(?:的)?|当前租户授权(?:的)?|公司|内部|我的|上传的|我上传的)?"
                              r"(?:知识库|内部资料|内部文件|公司文件|企业文件|内部文档|RAG(?:资料|知识库|文档)?|内网)")
_DESIGN = re.compile(r"(?:起草|拟定|设计|写一(?:个|份)|制定|给(?:我)?(?:出)?一(?:个|份)|做一(?:个|份)|"
                     r"生成|输出|形成|编写).{0,22}(?:方案|路线图|草案|草稿|试点计划|文档|建议)")
_PUBLIC_CLAUSE = re.compile(r"(?:参考|对照|对比|结合|查找|找|搜索|检索|查|看看?|借鉴|以及|和)\s*(?:一下)?\s*(?:最近(?:的)?|最新(?:的)?)?"
                            r"(?:公开(?:的)?[^，,；;。\n]{0,20}?(?:案例|资料|报告|信息|数据|文档)|网上(?:的)?(?:案例|资料|报告)|"
                            r"外部(?:公开)?(?:案例|报告|资料)|行业(?:公开)?(?:案例|报告|最佳实践)|同行(?:公开)?(?:案例|做法))")
_PUBLIC_WORDS = re.compile(r"公开(?:的)?(?:报道|新闻|简历|资料|履历|案例|演讲|论文|采访)|官网|官方公告")
_PUBLIC_ONLY = re.compile(r"^(?:(?:请|帮我|请帮我)?\s*(?:查|找|搜索|检索|看)(?:一些|一下)?\s*)?"
                          r"(?:最新|最近)?(?:的)?(?:公开|行业公开|网上公开)")
_PERSON_NAME_ONLY = re.compile(r"[\u4e00-\u9fff]{2,4}|[A-Z][A-Za-z'-]{1,24}(?:\s+[A-Z][A-Za-z'-]{1,24}){1,3}")
_COMMON_SURNAME = frozenset("赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛范彭郎鲁韦马方于任袁柳唐罗薛雷贺倪汤殷毕郝邬安傅皮卞齐康伍余元卜顾孟黄穆萧尹姚邵汪祁毛禹狄米贝明臧计伏成戴宋茅熊纪舒屈项祝董梁杜阮蓝闵席麻强贾路娄危童颜郭梅盛林钟徐邱骆高夏蔡田樊胡凌霍万程丁邓洪包陆荣翁梁江叶黎肖万欧司")
_PUBLIC_BIO = re.compile(r"(?P<name>埃隆[·・ ]?马斯克|马斯克|Elon Musk|比尔[·・ ]?盖茨|比尔盖茨|Bill Gates)"
                         r"(?P<question>是谁|的(?:公开)?(?:简历|履历|经历|介绍)|做过哪些公开项目)[？?。！!]*", re.I)
_NOT_PERSON = re.compile(r"新闻|政策|总结|案例|资料|您好|谢谢|好的|明白|继续|可以|无聊|天气|流程|查询|你好|帮助|公司|数据库|知识库|报销")

# Public subjects derived from a fixed vocabulary, never from internal text or tool output.
_TOPICS = (
    (re.compile(r"报销|费用报审|费用审核"), "报销自动化"),
    (re.compile(r"采购|三单对账"), "采购与对账自动化"),
    (re.compile(r"研发提效|代码评审|软件研发|编码"), "软件研发提效"),
    (re.compile(r"知识库|知识管理|知识助手"), "企业知识管理"),
    (re.compile(r"客服|工单"), "智能客服"),
    (re.compile(r"合同|法务"), "合同审核自动化"),
    (re.compile(r"人事|入职|员工培训"), "员工入职与培训"),
)


def database_requested(text):
    return bool(_DB_PREFIX.match(text) or _DB_ONLY.fullmatch(text))


def internal_scope(text):
    return bool(_CORP.search(text) or _INTERNAL_PREFIX.match(text))


def public_blocked(text):
    """Reject outbound references to the current company and no-web instructions."""
    return bool(_CORP.search(text) or _NO_WEB.search(text) or _INTERNAL_PREFIX.match(text) or database_requested(text))


def _topic(text):
    # Ambiguous multi-domain research requires a separately identified public topic.
    matching = [title for pattern, title in _TOPICS if pattern.search(text)]
    return matching[0] if len(matching) == 1 else None


def named_subject(text):
    if subject := person_request(text):
        if subject.isascii() or subject[0] in _COMMON_SURNAME:
            return subject
    return None


def _internal_question(text):
    clauses = re.split(r"[，,；;。\n]", text)
    internal_clauses = []
    for clause in clauses:
        if internal_scope(clause):
            query = _PUBLIC_CLAUSE.split(clause, maxsplit=1)[0].strip()
            query = re.sub(r"^(?:请|帮我|请帮我)?\s*(?:再|先)?\s*(?:根据|基于|依据|结合|参考)\s*", "", query)
            if query:
                internal_clauses.append(query)
    return "，".join(internal_clauses)[:512] or "当前企业相关内部制度"


def plan_sources(text, *, previous_question=None):
    """Returns None for requests owned by the existing business and chat routes."""
    if _DB_ONLY.fullmatch(text):
        if previous_question:
            return SourcePlan("database", "沿用上一问题，仅查数据库", previous_question)
        return SourcePlan("scope_required", "缺少数据库查询对象")
    if prefix := _DB_PREFIX.match(text):
        query = text[prefix.end():].strip()
        if not query:
            return SourcePlan("scope_required", "缺少数据库查询对象")
        return SourcePlan("database", "用户指定数据库", query)

    internal = internal_scope(text)
    design = bool(_DESIGN.search(text))
    external = _PUBLIC_CLAUSE.search(text)
    if internal and external and not _NO_WEB.search(text):
        # Separate at clause boundaries. Never use recovered evidence as a search query.
        topic = _topic(external[0]) or _topic(text)
        public = f"{topic} 企业公开实施案例" if topic else None
        return SourcePlan("mixed", "内部证据和公开资料独立查询", _internal_question(text),
                          public_query=public, topic=topic, draft=design)

    if internal:
        kind = "draft" if design else "knowledge"
        return SourcePlan(kind, "请求指向企业内部资料", text, named_subject(text), topic=_topic(text))

    if not _NO_WEB.search(text):
        bio = text[2:].rstrip("？?") + "是谁" if text.startswith("谁是") else text
        if match := _PUBLIC_BIO.fullmatch(bio):
            full_name = "比尔·盖茨" if re.search(r"盖茨|Gates", match["name"], re.I) else "埃隆·马斯克"
            return SourcePlan("public", "查询已知公开人物资料", public_query=full_name,
                              public_tool="public_encyclopedia_search")
        if _PUBLIC_ONLY.match(text) and external and (topic := _topic(text)):
            date = "最近 " if re.search(r"最近|最新", text) else ""
            return SourcePlan("public", "用户明确要求公开行业案例", public_query=f"{date}{topic} 企业公开实施案例")

    if subject := named_subject(text):
        if _PUBLIC_WORDS.search(text) and not _NO_WEB.search(text):
            return None  # Existing public search policy checks the explicitly scoped public request.
        return SourcePlan("knowledge", "姓名和人物事实优先查授权内部资料", text, subject)

    name = text.rstrip("。！!？?")
    if (_PERSON_NAME_ONLY.fullmatch(name) and not _NOT_PERSON.search(name)
            and (name.isascii() or name[0] in _COMMON_SURNAME)):
        return SourcePlan("knowledge", "仅提供姓名，先做内部人员资料匹配", name, name)

    # Bare, supported analytical questions use the same typed SQL entry as the catalog.
    if re.search(r"报价|文件", text):
        from packages.data_sources.query_plan import Rejected, parse
        try:
            parse(text)
        except Rejected:
            pass
        else:
            return SourcePlan("database", "结构化统计匹配受控只读数据库查询", text)
    return None
