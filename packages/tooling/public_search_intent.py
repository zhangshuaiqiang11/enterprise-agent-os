"""Classify public lookups and derive outbound text from user-authored input."""

import re


_EXPLICIT = re.compile(
    r"^(?:(?:请|请帮我|帮我|麻烦你)\s*)?(公开搜索|网上搜索|联网搜索|上网搜索|在网上搜一下|"
    r"在网上查一下|网上搜一下|网上查一下|搜索开源项目|搜索百科)\s*[：:]?\s*(.*?)\s*$", re.S,
)
TIME_REFERENCE = re.compile(
    r"(?P<days>(?:最近|过去|近)\s*(?P<count>[0-9]{1,3}|[二两三]?十[一二三四五六七八九]?|[一二两三四五六七八九])\s*[天日])|"
    r"(?P<today>今天|今日|今晨|今早)|"
    r"(?P<yesterday>昨天|昨日)|(?P<this_week>本周|这周)|(?P<last_week>上周)|"
    r"(?P<two_days>这两天|近两天|过去两天)|(?P<month>近一个月|最近一个月|过去一个月)|"
    r"(?P<recent>最近一周|过去一周|近一周|这几天|过去几天|近几天|这阵子|近来|最近|近期)"
)
_NEWS = re.compile(r"新闻|头条|时事|要闻|热点|大事件|大事|重大事件|新鲜事|新消息|消息面|消息")
_GENERIC_EVENT = re.compile(
    r"(?:都|又|到底)?(?:(?:有(?:没有)?(?:发生)?|出(?:了|现了)?)(?:些?(?:什么|啥)|哪些)"
    r"(?:值得关注的|新鲜的|重要的|大)?(?:事(?:件|情|儿)?|动静|动态)|"
    r"发生(?:了|过)?(?:些?(?:什么|啥)|哪些)(?:值得关注的|重要的|大)?(?:事(?:件|情|儿)?)?|"
    r"有(?:没有)?(?:啥|什么|哪些)值得(?:关注|留意)的?)"
)
_LOOKUP = re.compile(r"^(?:(?:请帮我|帮我|请问|请|麻烦帮我|麻烦你|能不能|能否)\s*)?"
                     r"(?:搜索|查询|检索|搜|查|看看|找|汇总|盘点|梳理|说说|讲讲)(?:一下)?\s*[：:]?\s*")
_ASK = re.compile(r"[?？]|什么|哪些|啥|有无|有没有|怎么样|如何了|了吗")
_PUBLIC_TOPIC = re.compile(r"全球|全世界|世界各地|国内外|国内政策|国际|海外|中国|美国|欧盟|欧洲|日本|韩国|人工智能|科技行业|科技圈|财经|公开报道|公开资料|"
                           r"网上|官网|官方公告|官方文档|开源项目|(?:最新|新)版本|[A-Za-z0-9][\w.+-]{1,35}的?更新", re.I)
_CURRENT = re.compile(r"最新|近况|动向|进展|现状|变化|更新|发布|动静")
_NOT_RETRIEVAL = re.compile(r"^\s*[“‘\"']|^(?:请问|请)?(?:什么是|何谓|解释|翻译|为什么|为何|怎么|怎样|如何)|"
                             r"(?:怎么|怎样|如何)(?:才能|去)?(?:搜索|查找|查|联网)|如何解读|"
                             r"(?:是什么|的定义|有何区别|什么意思)[？?。]?$|"
                             r"解释一下|举例|改写|翻译|编一|写(?:一个|一则|一篇)|假设|模拟|不要|别搜|别查|不用|不需要|不联网|不搜索|[;；]")
_NON_NEWS = re.compile(r"(?:手机|无线|个人|Wi-?Fi|网络|缓存|数据库)热点|热点(?:密码|连不上|连接|设置|代码|键|key)|新闻稿", re.I)
_PRIVATE = re.compile(
    r"(?i)(?:review-|quote-|PAY-\d|@(?:agent|history|kb|tool|connector|skill):|sk-[a-z0-9]|bearer\s|api[_ -]?key|password|密码|密钥|令牌|身份证|"
    r"内部成本|客户名单|私有记忆|内部文件|本(?:公司|部门|团队)|我们(?:的)?(?:公司|部门|团队|项目)|"
    r"公司内部|内部新闻|内网|知识库|我的简历|上传的|审批单|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\d[ -]?){11,})"
)
_MULTI_REQUEST = re.compile(r"(?:顺便|另外|再帮我|同时也)\s*(?:帮我)?(?:查|搜|看|办|核对|总结|汇总)")
_NONPUBLIC_SUBJECT = re.compile(r"我(?:们)?(?:自己|的|家|司|这边)|你(?:们)?(?:最近|还好|怎么样|的近况)|你我|"
                                r"企业内部|部门内部|团队内部|内部(?:动态|会议|消息|材料|资料|进展|计划)|组内|群里|工单|附件|报价|审批|报销|入职|"
                                r"(?:部门|项目组|小组|团队|班级)(?:的|里|有|发生)")
_SHORT_FOLLOWUP = re.compile(r"^(?:那|那么|另外)?\s*(?:(?:{time})(?:的)?(?:新闻|消息|要闻|大事)?|"
                             r"(?:还有|继续查)(?:呢|吗)?)\s*(?:呢|吗|如何|怎么样)?[？?。！!\s]*$".format(time=TIME_REFERENCE.pattern))

# A short answer to a research question can specify a scope, even without a verb.
_RESEARCH_SCOPE = re.compile(
    r"^(?:那就|主要看|重点看|只看|关注|关于)?\s*"
    r"(?:行业应用(?:与|和|及)?落地案例|落地案例|应用案例|模型与产品发布|公司动态|政策与监管|学术研究新进展|"
    r"软件(?:开发)?(?:和|与|及)?研发提效|研发提效|软件开发|金融|医疗|制造|工业质检|客服与销售|"
    r"国内|海外|国际|中国|美国|大模型|具身智能|代码评审|编码助手)"
    r"(?:的吧|就行|吧|呢|为主)?[？?。！!\s]*$", re.I,
)
_TIME_ONLY = re.compile(r"^(?:那就|主要看|重点看)?\s*(?:" + TIME_REFERENCE.pattern +
                        r")(?:的吧|的|吧|呢|为主)?[？?。！!\s]*$")
_AI_EVENTS = re.compile(r"(?:AI|人工智能)(?:的)?(?:事件|动态|案例|进展)", re.I)


def _refinement(text: str) -> tuple[str, str] | None:
    if _TIME_ONLY.fullmatch(text) and (time := TIME_REFERENCE.search(text)):
        return "time", time[0]
    if _RESEARCH_SCOPE.fullmatch(text):
        scope = re.sub(r"^(?:那就|主要看|重点看|只看|关注|关于)\s*|(?:的吧|就行|吧|呢|为主)?[？?。！!\s]*$", "", text)
        return "scope", scope
    return None


def _research_continuation(text: str, history: list[dict[str, str]], *, semantic: bool = False) -> dict | None:
    current = _refinement(text)
    if not current and semantic and _possible_scope(text):
        current = ("scope", text.strip(" ，,。？！?!"))
    if not current:
        return None
    refinements = [current]
    recent = history[-16:]
    for index in range(len(recent) - 1, -1, -1):
        message = recent[index]
        if message.get("role") != "user":
            continue
        prior = message.get("content", "").strip()
        if not _safe_for_auto_search(prior):
            return None
        # A server-recorded search query can include a scope previously
        # confirmed by the model. Only reuse the immediately paired result.
        following = recent[index + 1] if index + 1 < len(recent) else {}
        saved = following.get("public_search_query") if following.get("role") == "assistant" else None
        if saved and _safe_for_auto_search(saved):
            anchor = _web(saved)
        elif refinement := _refinement(prior):
            refinements.append(refinement)
            continue
        else:
            anchor = search_slots(prior)
        if not anchor or anchor["tool"] != "public_web_search":
            return None
        query = anchor["query"]
        if match := _AI_EVENTS.search(query):
            query = query[:match.start()] + "AI 公开动态" + query[match.end():]
        scopes = []
        for kind, value in reversed(refinements):
            if kind == "time":
                query = TIME_REFERENCE.sub("", query).strip(" ，,。？！?!")
                query = f"{value} {query}"
            elif value not in scopes:
                scopes.append(value)
        query = " ".join([query, *scopes])
        return _web(query) if len(query) <= 300 and _safe_for_auto_search(query) else None
    return None


def _possible_scope(text: str) -> bool:
    # Used only after the model identifies a continuation. Never accept a new
    # instruction or send arbitrary long chat messages to the public provider.
    return (2 <= len(text) <= 40 and _safe_for_auto_search(text)
            and not re.search(r"[\n:：;；。！？!?]|查|搜|请|帮|解释|什么|怎么|如何|为什么|我|你|他|她|真服|没用|算了", text))


def semantic_research_continuation(text: str, history: list[dict[str, str]] | None) -> dict | None:
    """Ground a model-confirmed scope refinement in a contiguous user request."""
    return _research_continuation(text.strip(), history or [], semantic=True)


def validate_query(query: str) -> str:
    from packages.orchestration.source_plan import public_blocked

    query = query.strip()
    if (not 1 <= len(query) <= 300 or any(char in query for char in "\r\n\x00")
            or _PRIVATE.search(query) or _MULTI_REQUEST.search(query) or public_blocked(query)):
        raise ValueError("仅允许不含内部编号、凭据、个人信息的单行公开搜索词")
    return query


def _safe_for_auto_search(text: str) -> bool:
    if _NOT_RETRIEVAL.search(text) or _NONPUBLIC_SUBJECT.search(text) or _NON_NEWS.search(text):
        return False
    try:
        validate_query(text)
    except ValueError:
        return False
    return True


def _web(query: str) -> dict:
    return {"tool": "public_web_search", "query": query}


def _previous_public_query(history: list[dict[str, str]]) -> str | None:
    # Only the server adds this field to an authorized public search turn.
    if history[-1].get("role") == "assistant" and (history[-1].get("chat_task") or {}).get("internal_knowledge"):
        return None
    if history[-1].get("role") == "assistant" and (query := history[-1].get("public_search_query")):
        return query
    for message in reversed(history[-8:]):
        if message.get("role") != "user":
            continue
        prior = message["content"].strip()
        if _SHORT_FOLLOWUP.fullmatch(prior):
            continue
        previous = search_slots(prior)
        return previous["query"] if previous and previous["tool"] == "public_web_search" else None
    return None


def search_slots(text: str, history: list[dict[str, str]] | None = None) -> dict | None:
    """Resolve explicit and high-confidence lookup requests without the model."""
    text = text.strip()
    if explicit := explicit_search_slots(text):
        return explicit
    if not _safe_for_auto_search(text):
        return None

    if history and (continued := _research_continuation(text, history)):
        return continued

    if history and _SHORT_FOLLOWUP.fullmatch(text):
        # Stop at the first substantive user turn. Assistant text cannot supply a search query.
        previous = _previous_public_query(history)
        if previous and _safe_for_auto_search(previous):
            if not (match := TIME_REFERENCE.search(text)):
                return _web(previous)
            topic = TIME_REFERENCE.sub("", previous).strip(" ，。？！?!").removeprefix("的").strip()
            return _web(f"{match[0]} {topic or '值得关注的公开新闻'}")

    return _direct_search_slots(text)


def explicit_search_slots(text: str) -> dict | None:
    if match := _EXPLICIT.fullmatch(text.strip()):
        kind = {"搜索开源项目": "public_repository_search", "搜索百科": "public_encyclopedia_search"}
        return {"tool": kind.get(match[1], "public_web_search"), "query": match[2]}
    return None


def _direct_search_slots(text: str) -> dict | None:
    lookup = _LOOKUP.match(text)
    query = text[lookup.end():].strip() if lookup else text
    timeframe = TIME_REFERENCE.search(query)
    event_question = TIME_REFERENCE.sub("", query).strip(" ，,？?。！!").rstrip("吗呢").strip()
    news = _NEWS.search(query) or (timeframe and (_AI_EVENTS.search(query) or _GENERIC_EVENT.fullmatch(event_question)
                                                 or _PUBLIC_TOPIC.search(query) and _GENERIC_EVENT.search(query)))
    if news and (lookup or _ASK.search(query) or timeframe):
        return _web(query if timeframe else f"最近 {query}")
    if lookup and _PUBLIC_TOPIC.search(query):
        return _web(query)
    return None


def semantic_search_slots(text: str) -> dict | None:
    """Gate a model's web-search recommendation without using model-generated text."""
    if not _safe_for_auto_search(text):
        return None
    if not (_PUBLIC_TOPIC.search(text) and (TIME_REFERENCE.search(text) or _CURRENT.search(text))):
        return None
    return _web(text)
