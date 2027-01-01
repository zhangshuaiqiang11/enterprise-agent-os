"""Public-only search: fixed destinations, bounded inputs/results, no tenant/history/token egress."""
import asyncio
import html
import os
import re
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

EXA_URL = "https://mcp.exa.ai/mcp?tools=web_search_exa"
SEARCH_TOOLS = {
    "public_web_search": "web",
    "public_repository_search": "github",
    "public_encyclopedia_search": "wiki",
}
_PREFIX = re.compile(r"^(?:请|帮我|请帮我)?\s*(公开搜索|网上搜索|联网搜索|上网搜索|在网上搜一下|在网上查一下|网上搜一下|网上查一下|搜索开源项目|搜索百科)\s*[：:]?\s*(.*?)\s*$", re.S)
_NEWS_PREFIX = re.compile(r"^(?:请帮我|帮我|请|麻烦帮我)?\s*(?:搜索|查询|检索|搜|查|看看)(?:一下)?\s*(.+)$")
_NEWS_TOPIC = re.compile(r"新闻|头条|时事|要闻|热点|大事件|大事|重大事件|发生了.{0,8}(?:什么|哪些).{0,8}(?:事|事件)")
_RELATIVE_DAY = re.compile(r"今天|今日|今晨|今早|昨天|昨日")
_PRIVATE = re.compile(
    r"(?i)(?:review-|quote-|PAY-\d|sk-[a-z0-9]|bearer\s|api[_ -]?key|password|密码|密钥|令牌|身份证|内部成本|客户名单|私有记忆|内部文件|本(?:公司|部门|团队)|我们(?:的)?(?:公司|部门|团队)|公司内部|内部新闻|内网|知识库|我的简历|上传的|审批单|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\d[ -]?){11,})"
)
_MULTI_REQUEST = re.compile(r"(?:顺便|另外|再帮我|同时也)\s*(?:帮我)?(?:查|搜|看|办|核对|总结|汇总)")


class PublicSearchRateLimited(RuntimeError):
    """The external search tool could not service this request within its quota."""


def search_slots(text: str) -> dict | None:
    text = text.strip()
    match = _PREFIX.fullmatch(text)
    if not match:
        news = _NEWS_PREFIX.fullmatch(text)
        query = news[1] if news else text
        if (len(query) <= 300 and _NEWS_TOPIC.search(query) and _RELATIVE_DAY.search(query)
                and (news or re.match(r"^(?:今天|今日|今晨|今早|昨天|昨日)", query))
                and not re.search(r"怎么|如何|为什么|不要|不用|别搜|别查|或不|[;；]", query)):
            return {"tool": "public_web_search", "query": query}
        return None
    provider = {"搜索开源项目": "github", "搜索百科": "wiki"}.get(match[1], "web")
    tool = next(name for name, value in SEARCH_TOOLS.items() if value == provider)
    return {"query": match[2], "tool": tool}


def validate_query(query: str) -> str:
    query = query.strip()
    if not 1 <= len(query) <= 300 or "\n" in query or _PRIVATE.search(query) or _MULTI_REQUEST.search(query):
        raise ValueError("仅允许不含内部编号、凭据、个人信息的单行公开搜索词")
    return query


def user_timezone(value: str | None = None) -> ZoneInfo:
    try:
        return ZoneInfo(value or os.getenv("AGENT_CHAT_DEFAULT_TIME_ZONE", "Asia/Shanghai"))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("时区须使用有效的 IANA 名称，例如 Asia/Shanghai") from exc


def resolve_search_day(query: str, zone: ZoneInfo, now: datetime | None = None) -> date | None:
    local_day = (now or datetime.now(UTC)).astimezone(zone).date()
    offset = {int(match in {"昨天", "昨日"}) for match in _RELATIVE_DAY.findall(query)}
    if len(offset) > 1:
        raise ValueError("请一次指定一个要核对的日期")
    return local_day - timedelta(days=offset.pop()) if offset else None


def verified_publication(item: dict, day: date, zone: ZoneInfo, now: datetime) -> dict | None:
    try:
        title, url = item["title"], item["url"]
        if not isinstance(title, str) or not isinstance(url, str):
            return None
        parts = urlsplit(url)
        published = datetime.fromisoformat(item["published_at"])
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or re.search(r"[\s<>\[\]()\\`\"\x00-\x1f]", url) or published.utcoffset() is None
                or published.astimezone(zone).date() != day or published > now):
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return {"title": _plain(title, 180), "url": url,
            "published_at": published.astimezone(zone).isoformat(timespec="seconds")}


def dated_results(blocks: list[str], day: date, zone: ZoneInfo, now: datetime) -> list[dict]:
    results = {}
    for block in blocks:
        # Exa MCP returns text records. Read the leading metadata fields only.
        records = re.split(r"(?m)^Title:[ \t]*", block)
        for record in records[1:]:
            header = re.match(r"([^\r\n]+)\r?\nURL:[ \t]*(\S+)[ \t]*\r?\nPublished:[ \t]*(\S+)", record)
            if not header:
                continue
            title, url, timestamp = header.groups()
            item = verified_publication({"title": title, "url": url, "published_at": timestamp}, day, zone, now)
            if item:
                results.setdefault(url, item)
    return sorted(results.values(), key=lambda item: datetime.fromisoformat(item["published_at"]), reverse=True)[:5]


def _plain(value, limit=350):
    clean = re.sub(r"<[^>]*>", "", str(value or ""))
    return html.unescape(clean).replace("\n", " ").strip()[:limit]


async def _public_get(http, url, params):
    # Only idempotent public reads, limited retry on connection failure.
    for attempt in range(2):
        try:
            return await http.get(url, params=params, timeout=httpx.Timeout(10, connect=5))
        except (httpx.ConnectTimeout, httpx.ConnectError):
            if attempt:
                raise
            await asyncio.sleep(0.3)


async def search_public(tool: str, query: str, *, publication_date: date | None = None, time_zone: str | None = None) -> dict:
    query = validate_query(query)
    if tool not in SEARCH_TOOLS:
        raise ValueError("Unknown search tool")
    provider = SEARCH_TOOLS[tool]
    zone = user_timezone(time_zone) if publication_date else None
    objective = "Find relevant authoritative public sources with titles and URLs. Extract only factual excerpts."
    if publication_date:
        query = _RELATIVE_DAY.sub(publication_date.isoformat(), query)
        objective = (f"Find original news reports published on {publication_date} in {zone.key}. "
                     "Exclude other dates. Preserve each result's Title, URL and Published timestamp with its UTC offset or Z.")
    # No Authorization header, session identity, conversation context, or custom URLs.
    async with asyncio.timeout(25):
        async with httpx.AsyncClient(timeout=12, follow_redirects=False, headers={
            "User-Agent": "EnterpriseAgentOS/1.0 (public-research)"
        }) as http:
            if provider == "github":
                response = await _public_get(http, "https://api.github.com/search/repositories",
                    params={"q": query, "per_page": 5})
                response.raise_for_status()
                return {"provider": "GitHub API", "results": [
                    {"title": _plain(item["full_name"], 180), "url": item["html_url"],
                     "summary": _plain(item.get("description"))}
                    for item in response.json().get("items", [])[:5]
                    if item.get("private") is False and str(item.get("html_url", "")).startswith("https://github.com/")
                ]}
            if provider == "wiki":
                lang = "zh" if re.search(r"[\u4e00-\u9fff]", query) else "en"
                response = await _public_get(http, f"https://{lang}.wikipedia.org/w/api.php",
                    params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 5})
                response.raise_for_status()
                return {"provider": "Wikipedia API", "results": [
                    {"title": _plain(item["title"], 180),
                     "url": f"https://{lang}.wikipedia.org/wiki/" + quote(item["title"].replace(" ", "_"), safe=""),
                     "summary": _plain(item.get("snippet"))}
                    for item in response.json().get("query", {}).get("search", [])[:5]
                ]}
            # Actual third-party MCP handshake, discovery, allowlisted tool invocation.
            async with streamable_http_client(EXA_URL, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    if not any(t.name == "web_search_exa" for t in tools.tools):
                        raise RuntimeError("Exa tool not advertised")
                    result = await session.call_tool("web_search_exa", {
                        "query": query, "numResults": 10 if publication_date else 5,
                        "objective": objective,
                    })
                    blocks = [b.text for b in result.content if getattr(b, "type", None) == "text"]
                    if result.isError:
                        if any(re.search(r"\b(?:429|too many requests|rate.limit|quota exceeded)\b", block[:500], re.I) for block in blocks):
                            raise PublicSearchRateLimited()
                        raise RuntimeError("Exa search failed")
                    if not blocks:
                        raise RuntimeError("Exa returned no text")
                    if publication_date:
                        return {"provider": "Exa MCP", "publication_date": publication_date.isoformat(),
                                "time_zone": zone.key, "results": dated_results(blocks, publication_date, zone, datetime.now(UTC))}
                    return {"provider": "Exa MCP", "excerpt": "\n".join(blocks)[:6000]}
